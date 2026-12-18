// Minimal CPython bridge for the shared SPSC rings. See docs/abi.md.
// The GIL serializes calls in this interpreter. Never release it mid-commit.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__ || ATOMIC_LLONG_LOCK_FREE != 2
#error Requires little endian with lock-free 64-bit atomics
#endif

enum { HEADER = 4096, DESC = 64, FREE_R = 64, FREE_W = 128,
       DONE_R = 192, DONE_W = 256, DROPS = 320 };

static uint32_t u32(const char *p) {
    uint32_t value;
    memcpy(&value, p, sizeof value);
    return value;
}

static PyObject *write_record(PyObject *self, PyObject *args) {
    Py_buffer view;
    const char *id, *data, *extra;
    Py_ssize_t id_len, size, extra_len;
    int kind;
    if (!PyArg_ParseTuple(args, "w*y#iy#y#", &view, &id, &id_len,
                          &kind, &data, &size, &extra, &extra_len))
        return NULL;

    char *base = view.buf;
    if (view.len < HEADER || ((uintptr_t)base % 8) ||
        memcmp(base, "HIND0001", 8) || id_len != 16 || extra_len > 32 ||
        kind < 1 || kind > 4) goto invalid;
    const uint64_t n = u32(base + 8), width = u32(base + 12);
    if (!n || n > (1u << 24) || width < 128 || width > (1u << 24) ||
        HEADER + n * (4 + 2 * DESC + width) != (uint64_t)view.len)
        goto invalid;

    #define AT(off) ((_Atomic uint64_t *)(base + (off)))
    uint64_t r = atomic_load_explicit(AT(FREE_R), memory_order_relaxed);
    uint64_t w = atomic_load_explicit(AT(DONE_W), memory_order_relaxed);
    uint64_t nbuf = (size + width - 1) / width;
    uint64_t count = nbuf ? nbuf : 1;
    if (nbuf > n || atomic_load_explicit(AT(FREE_W), memory_order_acquire) - r < nbuf ||
        w - atomic_load_explicit(AT(DONE_R), memory_order_acquire) > 2*n - count) {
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

static PyMethodDef methods[] = {
    {"write", write_record, METH_VARARGS, "Publish a whole record or return False."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_ring", NULL, -1, methods
};
PyMODINIT_FUNC PyInit__ring(void) { return PyModule_Create(&module); }
