package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"

	"hindsight/internal/agent"
	"hindsight/internal/pool"
	"hindsight/internal/report"
	"hindsight/internal/runtimecfg"
)

func main() {
	if err := run(); err != nil {
		log.Fatal(err)
	}
}
func run() error {
	var id pool.Identity
	cluster := sha256.Sum256([]byte(runtimecfg.Env("CLUSTER_ID", "local")))
	copy(id[:16], cluster[:16])
	rand.Read(id[16:])
	path := runtimecfg.Env("POOL_PATH", "/run/hindsight/pool")
	slots := runtimecfg.Int("POOL_SLOTS", 65536, 2, 1<<20)
	width := runtimecfg.Int("SLOT_BYTES", 2048, 128, 1<<20)
	p, err := pool.Create(path, slots, width, id)
	if err != nil {
		return err
	}
	defer p.Close()
	exp, err := report.New(p, runtimecfg.Env("SERVICE_NAME", "demo"), runtimecfg.Env("OTLP_ADDR", "collector:4317"), hex.EncodeToString(id[:]), map[string]string{"k8s.pod.name": os.Getenv("POD_NAME"), "service.instance.id": os.Getenv("POD_UID")})
	if err != nil {
		return err
	}
	defer exp.Close()
	link := agent.NewLink(id)
	var policies map[string]agent.Policy
	defaults := `{"head":{"weight":1,"local":500,"report":500},"slow":{"weight":2,"local":200,"report":200},"exception":{"weight":4,"local":200,"report":500}}`
	if err = json.Unmarshal([]byte(runtimecfg.Env("POLICIES", defaults)), &policies); err != nil {
		return err
	}
	svc, err := agent.New(p, link, exp, runtimecfg.Int("REPORT_RATE", 1000, 0, 1000000), policies)
	if err != nil {
		return err
	}
	svc.Register()
	mux := http.NewServeMux()
	mux.HandleFunc("GET /state", svc.Status)
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	runtimecfg.Serve(ctx, mux, link.Ready.Load)
	creds := runtimecfg.Credentials()
	log.Printf("agent %x with %d slots of %d bytes", id, slots, width)
	go func() {
		if err := link.Run(ctx, runtimecfg.Env("COORDINATOR", "coordinator:50051"), creds); err != nil {
			log.Fatal(err)
		}
	}()
	return svc.Run(ctx)
}
