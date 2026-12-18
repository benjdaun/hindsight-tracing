// Package runtimecfg provides common process configuration and listeners.
package runtimecfg

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"log"
	"net/http"
	"os"
	"strconv"
	"time"

	"github.com/prometheus/client_golang/prometheus/promhttp"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/credentials/insecure"
)

func Env(key, fallback string) string {
	if s := os.Getenv(key); s != "" {
		return s
	}
	return fallback
}
func Int(key string, fallback, min, max int) int {
	n, err := strconv.Atoi(Env(key, strconv.Itoa(fallback)))
	if err != nil || n < min || n > max {
		log.Fatalf("%s must be in [%d, %d]", key, min, max)
	}
	return n
}

// Credentials uses a private trust bundle for the demo control plane.
func Credentials() credentials.TransportCredentials {
	dir := os.Getenv("TLS_DIR")
	if dir == "" {
		if os.Getenv("ALLOW_INSECURE") != "1" {
			log.Fatal("TLS_DIR required (set ALLOW_INSECURE=1 for an isolated demo)")
		}
		return insecure.NewCredentials()
	}
	cert, err := tls.LoadX509KeyPair(dir+"/tls.crt", dir+"/tls.key")
	if err != nil {
		log.Fatal(err)
	}
	ca, err := os.ReadFile(dir + "/ca.crt")
	if err != nil {
		log.Fatal(err)
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(ca) {
		log.Fatal("invalid CA")
	}
	return credentials.NewTLS(&tls.Config{
		MinVersion: tls.VersionTLS13, Certificates: []tls.Certificate{cert},
		RootCAs: roots, ClientCAs: roots, ClientAuth: tls.RequireAndVerifyClientCert,
	})
}
func Serve(ctx context.Context, mux *http.ServeMux, ready func() bool) {
	mux.Handle("/metrics", promhttp.Handler())
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(http.StatusOK) })
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		if !ready() {
			http.Error(w, "not ready", 503)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	srv := &http.Server{Addr: Env("ADMIN_ADDR", ":9090"), Handler: mux, ReadHeaderTimeout: 3 * time.Second, WriteTimeout: 10 * time.Second}
	go func() { <-ctx.Done(); srv.Close() }()
	go func() {
		if err := srv.ListenAndServe(); err != http.ErrServerClosed {
			log.Fatal(err)
		}
	}()
}
