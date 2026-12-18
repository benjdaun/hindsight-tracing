// Command load measures closed-loop HTTP latency from inside Compose.
// No requests are issued against the host network or a public endpoint.
package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"slices"
	"sync"
	"time"
)

type sample struct {
	Mode                              string
	DelayMS, Users, Requests, Errors  int
	Seconds, RPS, P50MS, P95MS, P99MS float64
}
type clientStats struct {
	latency []time.Duration
	errors  int
}

var client = &http.Client{Transport: &http.Transport{MaxIdleConnsPerHost: 256, DisableCompression: true}, Timeout: 5 * time.Second}

func run(mode string, n, delay int, duration time.Duration) sample {
	host := "gateway"
	if mode == "off" {
		host = "plain-gateway"
	}
	url := fmt.Sprintf("http://%s:8000/demo/normal?delay=%d", host, delay)
	start := time.Now()
	stop := start.Add(duration)
	var wg sync.WaitGroup
	result := make([]clientStats, n)
	for i := range n {
		wg.Go(func() {
			s := &result[i]
			for time.Now().Before(stop) {
				t := time.Now()
				resp, err := client.Get(url)
				if err != nil {
					s.errors++
					continue
				}
				body, err := io.ReadAll(resp.Body)
				resp.Body.Close()
				if err != nil || resp.StatusCode != 200 || !bytes.Contains(body, []byte("available")) {
					s.errors++
					continue
				}
				s.latency = append(s.latency, time.Since(t))
			}
		})
	}
	wg.Wait()
	s := sample{Mode: mode, Users: n, DelayMS: delay, Seconds: time.Since(start).Seconds()}
	var all []time.Duration
	for _, v := range result {
		s.Errors += v.errors
		all = append(all, v.latency...)
	}
	slices.Sort(all)
	s.Requests = len(all)
	s.RPS = float64(len(all)) / s.Seconds
	if len(all) > 0 {
		percentile := func(p int) float64 { return float64(all[(p*len(all)-1)/100]) / 1e6 }
		s.P50MS, s.P95MS, s.P99MS = percentile(50), percentile(95), percentile(99)
	}
	return s
}
func main() {
	users := flag.Int("users", 16, "concurrent closed-loop clients")
	seconds := flag.Duration("duration", 8*time.Second, "measured duration per trial")
	warm := flag.Duration("warm", 2*time.Second, "warmup per trial")
	rounds := flag.Int("rounds", 5, "pairs of trials")
	delay := flag.Int("delay", 10, "inventory delay in ms")
	mode := flag.String("mode", "both", "both, off or on")
	flag.Parse()
	if *users < 1 || *users > 256 || *seconds <= 0 || *rounds < 1 || (*mode != "both" && *mode != "off" && *mode != "on") {
		flag.Usage()
		os.Exit(2)
	}
	order := []string{"off", "on"}
	out := json.NewEncoder(os.Stdout)
	for range *rounds {
		for _, m := range order {
			if *mode != "both" && m != *mode {
				continue
			}
			if *warm > 0 {
				run(m, *users, *delay, *warm)
			}
			s := run(m, *users, *delay, *seconds)
			out.Encode(s)
			if s.Errors > 0 || s.Requests == 0 {
				os.Exit(1)
			}
		}
		slices.Reverse(order)
	}
}
