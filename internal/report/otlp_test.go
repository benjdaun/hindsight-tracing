package report

import (
	"bytes"
	"encoding/binary"
	"hindsight/internal/pool"
	"testing"
)

func TestPacked(t *testing.T) {
	e := &Exporter{service: "test"}
	r := pool.Record{Trace: pool.ID{1}, Kind: pool.Packed}
	raw := make([]byte, 23)
	binary.LittleEndian.PutUint32(raw, 3)
	binary.LittleEndian.PutUint64(raw[4:], 99)
	copy(raw[12:], "parent01abc")
	out, err := e.decode(r, bytes.Repeat(raw, 2))
	if err != nil {
		t.Fatal(err)
	}
	spans := out[0].ScopeSpans[0].Spans
	if len(spans) != 2 || string(spans[1].ParentSpanId) != "parent01" || spans[0].StartTimeUnixNano != 99 ||
		string(spans[0].Attributes[0].Value.GetBytesValue()) != "abc" {
		t.Fatal(spans)
	}
	if _, err = e.decode(r, raw[:21]); err == nil {
		t.Fatal("truncated event accepted")
	}
}
