package main

import (
	"context"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"

	"google.golang.org/grpc"
	control "hindsight/control/v1"
	"hindsight/internal/coordinator"
	"hindsight/internal/runtimecfg"
)

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	observations := os.Getenv("OBSERVATIONS") == "1"
	hub := coordinator.New(observations)
	l, err := net.Listen("tcp", runtimecfg.Env("GRPC_ADDR", ":50051"))
	if err != nil {
		log.Fatal(err)
	}
	srv := grpc.NewServer(grpc.Creds(runtimecfg.Credentials()), grpc.MaxRecvMsgSize(64<<10))
	control.RegisterControlServer(srv, hub)
	mux := http.NewServeMux()
	if observations {
		mux.HandleFunc("GET /observations", hub.Observations)
	}
	runtimecfg.Serve(ctx, mux, func() bool { return true })
	go hub.Run(ctx)
	go func() { <-ctx.Done(); srv.Stop() }()
	log.Printf("control listening on %s", l.Addr())
	if err = srv.Serve(l); err != nil {
		log.Fatal(err)
	}
}
