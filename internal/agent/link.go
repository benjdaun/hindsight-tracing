package agent

import (
	"context"
	"log"
	"sync/atomic"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/keepalive"
	control "hindsight/control/v1"
	"hindsight/internal/pool"
)

// Link separates blocking stream operations from the single-owner index.
// The index periodically replays announcements after reconnect.
type Link struct {
	ID         pool.Identity
	Out        chan *control.Frame
	In         chan *control.Selection
	Registered chan struct{}
	Ready      atomic.Bool
}

func NewLink(id pool.Identity) *Link {
	return &Link{ID: id, Out: make(chan *control.Frame, 1024), In: make(chan *control.Selection, 1024), Registered: make(chan struct{}, 1)}
}
func (l *Link) Run(ctx context.Context, addr string, creds credentials.TransportCredentials) error {
	cc, err := grpc.NewClient(addr, grpc.WithTransportCredentials(creds), grpc.WithKeepaliveParams(keepalive.ClientParameters{Time: 5 * time.Minute, Timeout: 10 * time.Second}))
	if err != nil {
		return err
	}
	defer cc.Close()
	client := control.NewControlClient(cc)
	delay := 100 * time.Millisecond
	for ctx.Err() == nil {
		err = l.session(ctx, client)
		if l.Ready.Swap(false) {
			delay = 100 * time.Millisecond
		}
		if ctx.Err() != nil {
			break
		}
		log.Printf("control disconnected: %v, reconnect in %s", err, delay)
		select {
		case <-ctx.Done():
			return nil
		case <-time.After(delay):
		}
		delay = min(delay*2, 2*time.Second)
	}
	return nil
}
func (l *Link) session(parent context.Context, client control.ControlClient) error {
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	stream, err := client.Connect(ctx, grpc.WaitForReady(true))
	if err != nil {
		return err
	}
	if err = stream.Send(&control.Frame{Agent: l.ID[:]}); err != nil {
		return err
	}
	if _, err = stream.Recv(); err != nil {
		return err
	}
	l.Ready.Store(true)
	select {
	case l.Registered <- struct{}{}:
	default:
	}
	done := make(chan error, 1)
	go func() {
		for {
			sel, err := stream.Recv()
			if err != nil {
				done <- err
				return
			}
			if control.Valid(sel) {
				select {
				case l.In <- sel:
				case <-ctx.Done():
					return
				}
			}
		}
	}()
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case err := <-done:
			return err
		case frame := <-l.Out:
			if err = stream.Send(frame); err != nil {
				return err
			}
		}
	}
}
