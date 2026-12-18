// Minimal CPython bridge for the shared SPSC rings. See docs/abi.md.
// The GIL serializes calls in this interpreter. Never release it mid-commit.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__ || ATOMIC_LLONG_LOCK_FREE != 2
#error Requires little endian with lock-free 64-bit atomics
#endif

enum { HEADER = 4096, DESC = 64, FREE_R = 64, FREE_W = 128,
       DONE_R = 192, DONE_W = 256, DROPS = 320, OPEN = 384 };

static uint32_t u32(const char *p) {
    uint32_t value;
    memcpy(&value, p, sizeof value);
    return value;
}

static int geometry(Py_buffer *view) {
    char *base = view->buf;
    if (view->len < HEADER || ((uintptr_t)base % 8) || memcmp(base, "HIND0001", 8))
        return 0;
    uint64_t n = u32(base + 8), width = u32(base + 12);
    return n && n <= (1u << 24) && width >= 128 && width <= (1u << 24) &&
        HEADER + n * (4 + 2 * DESC + width) == (uint64_t)view->len;
}

#define AT(off) ((_Atomic uint64_t *)(base + (off)))

static PyObject *write_record(PyObject *self, PyObject *args) {
    Py_buffer view;
    const char *id, *data, *extra;
    Py_ssize_t id_len, size, extra_len;
    int kind;
    if (!PyArg_ParseTuple(args, "w*y#iy#y#", &view, &id, &id_len,
                          &kind, &data, &size, &extra, &extra_len))
        return NULL;

    char *base = view.buf;
    if (!geometry(&view) || id_len != 16 || extra_len > 32 ||
        (kind < 1 || kind > 6 || kind == 5)) goto invalid;
    const uint64_t n = u32(base + 8), width = u32(base + 12);
    uint64_t r = atomic_load_explicit(AT(FREE_R), memory_order_relaxed);
    uint64_t w = atomic_load_explicit(AT(DONE_W), memory_order_relaxed);
    uint64_t nbuf = (size + width - 1) / width;
    uint64_t count = nbuf ? nbuf : 1;
    if (nbuf > n || atomic_load_explicit(AT(FREE_W), memory_order_acquire) - r < nbuf ||
        w - atomic_load_explicit(AT(DONE_R), memory_order_acquire) +
            atomic_load_explicit(AT(OPEN), memory_order_relaxed) > 2*n - count) {
        atomic_fetch_add_explicit(AT(DROPS), 1, memory_order_relaxed);
        PyBuffer_Release(&view);
        Py_RETURN_FALSE;
    }
    char *ids = base + HEADER;
    char *descs = ids + n * 4;
    char *payloads = descs + 2*n*DESC;
    for (uint64_t i = 0; i < count; ++i) {
        char *d = descs + ((w + i) % (2*n)) * DESC;
        memcpy(d, id, 16);
        memset(d+16, 0, DESC-16);
        d[16] = (char)kind;
        d[17] = (i == 0) | ((i+1 == count) << 1);
        uint32_t len = (uint64_t)size > width ? (uint32_t)width : (uint32_t)size;
        if (len) {
            uint32_t slot = u32(ids + ((r + i) % n) * 4);
            if (slot >= n) goto invalid;
            memcpy(payloads + slot * width, data, len);
            memcpy(d+20, &len, 4);
            memcpy(d+24, &slot, 4);
            data += len;
            size -= len;
        }
        if (!i) {
            memcpy(d+32, extra, extra_len);
            if (kind == 1) {
                struct timespec now;
                clock_gettime(CLOCK_REALTIME, &now);
                uint64_t ts = (uint64_t)now.tv_sec * 1000000000 + now.tv_nsec;
                memcpy(d+32, &ts, 8);
            }
        }
    }
    if (nbuf) atomic_store_explicit(AT(FREE_R), r + nbuf, memory_order_release);
    atomic_store_explicit(AT(DONE_W), w + count, memory_order_release);
    PyBuffer_Release(&view);
    Py_RETURN_TRUE;
invalid:
    PyBuffer_Release(&view);
    PyErr_SetString(PyExc_ValueError, "invalid Hindsight record or mapping");
    return NULL;
}


// Raw tracepoints share one slot per active request until it fills. Reserve
// descriptor capacity while writing so a close never has to wait for space.
// This is producer-local state. The agent sees only complete descriptors.
typedef struct {
    Py_buffer view;
    uint64_t n, width;
    uint32_t slot, used;
    char id[16];
    char *data;
} Writer;

static void publish(Writer *t) {
    if (!t->used) return;
    char *base = t->view.buf;
    uint64_t w = atomic_load_explicit(AT(DONE_W), memory_order_relaxed);
    char *d = base + HEADER + t->n*4 + ((w % (2*t->n)) * DESC);
    memcpy(d, t->id, 16);
    memset(d+16, 0, DESC-16);
    d[16] = 5; // packed raw events
    d[17] = 3;
    memcpy(d+20, &t->used, 4);
    memcpy(d+24, &t->slot, 4);
    atomic_fetch_sub_explicit(AT(OPEN), 1, memory_order_relaxed);
    atomic_store_explicit(AT(DONE_W), w+1, memory_order_release);
    t->used = 0;
}

#define WRITER "hindsight.writer"
static void destroy_writer(PyObject *capsule) {
    Writer *t = PyCapsule_GetPointer(capsule, WRITER);
    if (t) {
        // Normal request teardown explicitly flushes. Do not publish from
        // finalizers, which may also run in a forked child.
        PyBuffer_Release(&t->view);
        PyMem_Free(t);
    }
}
static PyObject *new_writer(PyObject *self, PyObject *args) {
    Py_buffer view;
    const char *id;
    Py_ssize_t id_len;
    if (!PyArg_ParseTuple(args, "w*y#", &view, &id, &id_len)) return NULL;
    if (!geometry(&view) || id_len != 16) {
        PyBuffer_Release(&view);
        PyErr_SetString(PyExc_ValueError, "invalid Hindsight mapping or ID");
        return NULL;
    }
    Writer *t = PyMem_Calloc(1, sizeof *t);
    if (!t) { PyBuffer_Release(&view); return PyErr_NoMemory(); }
    t->view = view;
    t->n = u32((char*)view.buf + 8);
    t->width = u32((char*)view.buf + 12);
    memcpy(t->id, id, 16);
    PyObject *capsule = PyCapsule_New(t, WRITER, destroy_writer);
    if (!capsule) { PyBuffer_Release(&view); PyMem_Free(t); }
    return capsule;
}
static PyObject *flush_writer(PyObject *self, PyObject *capsule) {
    Writer *t = PyCapsule_GetPointer(capsule, WRITER);
    if (!t) return NULL;
    publish(t);
    Py_RETURN_NONE;
}
static PyObject *append_event(PyObject *self, PyObject *args) {
    PyObject *capsule;
    const char *data, *parent;
    Py_ssize_t size, plen;
    if (!PyArg_ParseTuple(args, "Oy#y#", &capsule, &data, &size, &parent, &plen))
        return NULL;
    Writer *t = PyCapsule_GetPointer(capsule, WRITER);
    if (!t) return NULL;
    if (plen != 0 && plen != 8) {
        PyErr_SetString(PyExc_ValueError, "expected 8-byte parent ID");
        return NULL;
    }
    uint64_t need = (uint64_t)size + 20;
    if (need + t->used > t->width) publish(t);
    if (need > t->width) Py_RETURN_NONE; // use fragmented record path
    if (!t->used) {
        char *base = t->view.buf;
        uint64_t r = atomic_load_explicit(AT(FREE_R), memory_order_relaxed);
        uint64_t w = atomic_load_explicit(AT(DONE_W), memory_order_relaxed);
        if (r == atomic_load_explicit(AT(FREE_W), memory_order_acquire) ||
            w - atomic_load_explicit(AT(DONE_R), memory_order_acquire) +
              atomic_load_explicit(AT(OPEN), memory_order_relaxed) >= t->n*2) {
            atomic_fetch_add_explicit(AT(DROPS), 1, memory_order_relaxed);
            Py_RETURN_FALSE;
        }
        t->slot = u32(base + HEADER + (r % t->n)*4);
        if (t->slot >= t->n) {
            PyErr_SetString(PyExc_ValueError, "invalid slot");
            return NULL;
        }
        t->data = base + HEADER + t->n * (4 + DESC*2) + t->slot*t->width;
        atomic_fetch_add_explicit(AT(OPEN), 1, memory_order_relaxed);
        atomic_store_explicit(AT(FREE_R), r+1, memory_order_release);
    }
    char *p = t->data + t->used;
    struct timespec now;
    clock_gettime(CLOCK_REALTIME, &now);
    uint64_t ns = (uint64_t)now.tv_sec*1000000000 + now.tv_nsec;
    uint32_t len = (uint32_t)size;
    memcpy(p, &len, 4);
    memcpy(p+4, &ns, 8);
    if (plen) memcpy(p+12, parent, 8);
    else memset(p+12, 0, 8);
    memcpy(p+20, data, size);
    t->used += (uint32_t)need;
    Py_RETURN_TRUE;
}

static PyMethodDef methods[] = {
    {"writer", new_writer, METH_VARARGS, "Open a raw writer."},
    {"append", append_event, METH_VARARGS, "Append a timestamped event."},
    {"flush", flush_writer, METH_O, "Commit the open slot."},
    {"write", write_record, METH_VARARGS, "Publish a whole record or return False."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_ring", NULL, -1, methods
};
PyMODINIT_FUNC PyInit__ring(void) { return PyModule_Create(&module); }
