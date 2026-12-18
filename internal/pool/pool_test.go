package pool

import (
	"bytes"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func python(t *testing.T) string {
	t.Helper()
	if exe := os.Getenv("HINDSIGHT_PYTHON"); exe != "" {
		return exe
	}
	exe, err := filepath.Abs("../../.venv/bin/python")
	if err != nil {
		t.Fatal(err)
	}
	if _, err = os.Stat(exe); err != nil {
		t.Skip("set HINDSIGHT_PYTHON for cross-language tests")
	}
	return exe
}

func TestABI(t *testing.T) {
	path := filepath.Join(t.TempDir(), "pool")
	p, err := Create(path, 4, 128, Identity{5})
	if err != nil {
		t.Fatal(err)
	}
	defer p.Close()
	out, err := exec.Command(python(t), "-c", `
import sys
from hindsight.pool import Pool
p=Pool(sys.argv[1])
assert p.identity[0]==5
assert Pool(sys.argv[1]).identity is None
tid=b'x'*16
assert p.publish(tid,1,b'A'*297)
assert not p.publish(tid,1,b'B'*129)
assert p.publish(tid,2,b'C'*128)
assert not p.publish(tid,1,b'D')
assert p.publish(tid,3,b'',b'z'*32)
`, path).CombinedOutput()
	if err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	if p.Drops() != 2 || p.Available() != 0 {
		t.Fatal(p.Drops(), p.Available())
	}
	for i, payload := range [][]byte{bytes.Repeat([]byte{'A'}, 297), bytes.Repeat([]byte{'C'}, 128), nil} {
		r, ok, err := p.Next()
		if !ok || err != nil || r.Kind != byte(i+1) || !bytes.Equal(p.Payload(r), payload) {
			t.Fatal(i, r, err)
		}
		if i == 2 && r.Extra[31] != 'z' {
			t.Fatal("breadcrumb truncated")
		}
		p.Release(r)
	}
	if p.Available() != 4 {
		t.Fatal(p.Available())
	}
}

func TestConcurrentRollover(t *testing.T) {
	path := filepath.Join(t.TempDir(), "pool")
	p, err := Create(path, 32, 128, Identity{5})
	if err != nil {
		t.Fatal(err)
	}
	defer p.Close()
	cmd := exec.Command(python(t), "-c", `
import sys,time
from hindsight.pool import Pool
p=Pool(sys.argv[1])
for i in range(20000):
    while not p.publish(i.to_bytes(16, 'little'),1,bytes([i%256])*(1+i%360)):
        time.sleep(0)
`, path)
	cmd.Stderr = os.Stderr
	if err = cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer cmd.Process.Kill()
	deadline := time.Now().Add(15 * time.Second)
	for i := 0; i < 20000; {
		r, ok, err := p.Next()
		if err != nil {
			t.Fatal(err)
		}
		if !ok {
			if time.Now().After(deadline) {
				t.Fatalf("stuck at %d", i)
			}
			time.Sleep(time.Microsecond)
			continue
		}
		if le.Uint64(r.Trace[:]) != uint64(i) || !bytes.Equal(p.Payload(r), bytes.Repeat([]byte{byte(i)}, 1+i%360)) {
			t.Fatalf("torn record %d", i)
		}
		p.Release(r)
		i++
	}
	if err := cmd.Wait(); err != nil {
		t.Fatal(err)
	}
}
func TestMalformed(t *testing.T) {
	p, err := Create(filepath.Join(t.TempDir(), "pool"), 4, 128, Identity{})
	if err != nil {
		t.Fatal(err)
	}
	defer p.Close()
	p.store(doneW, 1)
	if _, _, err := p.Next(); err == nil {
		t.Fatal("bad descriptor accepted")
	}
}
