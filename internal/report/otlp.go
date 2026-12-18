// Package report owns all payload decoding. Only selected batches reach it.
package report

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promauto"
	"slices"
	"time"

	"hindsight/internal/agent"
	"hindsight/internal/pool"

	collect "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	common "go.opentelemetry.io/proto/otlp/common/v1"
	resource "go.opentelemetry.io/proto/otlp/resource/v1"
	trace "go.opentelemetry.io/proto/otlp/trace/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
)

// Count the demo ingress span once, even when late records split a trace
// across batches or several sidecars contribute to the same trace.
var collected = promauto.NewCounterVec(prometheus.CounterOpts{
	Name: "hindsight_gateway_traces_collected_total",
	Help: "Gateway server spans acknowledged by the Collector by selection reason.",
}, []string{"reason"})

var reasons = []string{"head", "manual", "exception", "slow", "queue", "fanout", "after", "raw", "other"}

func init() {
	for _, reason := range reasons {
		collected.WithLabelValues(reason)
	}
}

func countGateway(req *collect.ExportTraceServiceRequest, reason string) {
	if !slices.Contains(reasons, reason) {
		reason = "other"
	}
	for _, rs := range req.ResourceSpans {
		for _, scope := range rs.ScopeSpans {
			for _, span := range scope.Spans {
				if span.Name == "gateway" && span.Kind == trace.Span_SPAN_KIND_SERVER {
					collected.WithLabelValues(reason).Inc()
				}
			}
		}
	}
}

type Exporter struct {
	pool    *pool.Pool
	meta    *resource.Resource
	agentID *common.KeyValue
	cc      *grpc.ClientConn
	client  collect.TraceServiceClient
}

func New(p *pool.Pool, service, addr, agentID string, extra map[string]string) (*Exporter, error) {
	cc, err := grpc.NewClient(addr, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		return nil, err
	}
	identity := attr("hindsight.agent.id", agentID)
	meta := &resource.Resource{Attributes: []*common.KeyValue{attr("service.name", service), identity}}
	for k, v := range extra {
		if v != "" {
			meta.Attributes = append(meta.Attributes, attr(k, v))
		}
	}
	return &Exporter{p, meta, identity, cc, collect.NewTraceServiceClient(cc)}, nil
}
func (e *Exporter) Close() error { return e.cc.Close() }

func attr(name, value string) *common.KeyValue {
	return &common.KeyValue{Key: name, Value: &common.AnyValue{Value: &common.AnyValue_StringValue{StringValue: value}}}
}
func (e *Exporter) decode(r pool.Record, data []byte) ([]*trace.ResourceSpans, error) {
	if r.Kind == pool.OTLP {
		var req collect.ExportTraceServiceRequest
		if err := proto.Unmarshal(data, &req); err != nil {
			return nil, err
		}
		for _, rs := range req.ResourceSpans {
			if rs.Resource == nil {
				rs.Resource = &resource.Resource{}
			}
			setResourceAttribute(rs.Resource, e.agentID)
		}
		return req.ResourceSpans, nil
	}
	var spans []*trace.Span
	if r.Kind == pool.Span {
		s := new(trace.Span)
		if err := proto.Unmarshal(data, s); err != nil {
			return nil, err
		}
		spans = []*trace.Span{s}
	} else if r.Kind == pool.Packed {
		for len(data) > 0 {
			if len(data) < 20 {
				return nil, fmt.Errorf("short event header")
			}
			size := int(binary.LittleEndian.Uint32(data))
			if size > len(data)-20 {
				return nil, fmt.Errorf("short event payload")
			}
			spans = append(spans, rawSpan(r.Trace, data[4:20], data[20:20+size]))
			data = data[20+size:]
		}
	} else {
		spans = []*trace.Span{rawSpan(r.Trace, r.Extra[:16], data)}
	}
	return []*trace.ResourceSpans{{
		Resource:   e.meta,
		ScopeSpans: []*trace.ScopeSpans{{Scope: &common.InstrumentationScope{Name: "hindsight.direct"}, Spans: spans}},
	}}, nil
}

func setResourceAttribute(r *resource.Resource, attr *common.KeyValue) {
	for i, existing := range r.Attributes {
		if existing.GetKey() == attr.Key {
			r.Attributes[i] = attr
			return
		}
	}
	r.Attributes = append(r.Attributes, attr)
}

func rawSpan(tid pool.ID, meta, data []byte) *trace.Span {
	id := make([]byte, 8)
	rand.Read(id)
	ts := binary.LittleEndian.Uint64(meta[:8])
	span := &trace.Span{Name: "hindsight.tracepoint", TraceId: tid[:], SpanId: id, StartTimeUnixNano: ts, EndTimeUnixNano: ts + 1000,
		Attributes: []*common.KeyValue{{Key: "hindsight.payload", Value: &common.AnyValue{Value: &common.AnyValue_BytesValue{BytesValue: data}}}}}
	if binary.LittleEndian.Uint64(meta[8:16]) != 0 {
		span.ParentSpanId = meta[8:16]
	}
	return span
}

func (e *Exporter) Export(ctx context.Context, b agent.Batch) error {
	req := &collect.ExportTraceServiceRequest{}
	reason := attr("hindsight.trigger.reason", b.Selection.Reason)
	primary := attr("hindsight.trigger.primary", hex.EncodeToString(b.Selection.TraceId))
	selected := &common.KeyValue{Key: "hindsight.triggered", Value: &common.AnyValue{Value: &common.AnyValue_BoolValue{BoolValue: true}}}
	size := 0
	for _, r := range b.Records {
		spans, err := e.decode(r, e.pool.Payload(r))
		if err != nil {
			return err
		}
		for _, rs := range spans {
			for _, scope := range rs.ScopeSpans {
				for _, s := range scope.Spans {
					if !bytes.Equal(s.TraceId, r.Trace[:]) {
						return fmt.Errorf("trace ID mismatch")
					}
					s.Attributes = append(s.Attributes, reason, primary, selected)
				}
			}
			n := proto.Size(rs) + 8
			if size > 0 && size+n > 3<<20 {
				if err := e.send(ctx, req, b.Selection.Reason); err != nil {
					return err
				}
				req = &collect.ExportTraceServiceRequest{}
				size = 0
			}
			req.ResourceSpans = append(req.ResourceSpans, rs)
			size += n
		}
	}
	if size > 0 {
		return e.send(ctx, req, b.Selection.Reason)
	}
	return nil
}

func (e *Exporter) send(ctx context.Context, req *collect.ExportTraceServiceRequest, reason string) error {
	for delay := 50 * time.Millisecond; ; delay = min(2*delay, 500*time.Millisecond) {
		resp, err := e.client.Export(ctx, req)
		if err == nil {
			if resp.GetPartialSuccess().GetRejectedSpans() != 0 {
				return fmt.Errorf("collector rejected spans: %s", resp.GetPartialSuccess())
			}
			countGateway(req, reason)
			return nil
		}
		switch status.Code(err) {
		case codes.Unavailable, codes.DeadlineExceeded, codes.ResourceExhausted:
		default:
			return err
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(delay):
		}
	}
}
