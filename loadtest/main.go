// Command loadtest measures latency and throughput of the Emergency Response MAS API.
//
//	go run . -url http://127.0.0.1:8765 -duration 30s -c 8 -mix health=1,list=1,get=1,cached-run=1
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"maps"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"text/tabwriter"
	"time"
)

func parseFlags(args []string, stderr io.Writer) (config, bool, error) {
	fs := flag.NewFlagSet("loadtest", flag.ContinueOnError)
	fs.SetOutput(stderr)
	var cfg config
	var mix, cached string
	var jsonOut bool
	fs.StringVar(&cfg.baseURL, "url", "", "base URL of the API, e.g. http://127.0.0.1:8765 (required)")
	fs.DurationVar(&cfg.duration, "duration", 0, "how long to run (default 30s when -n is not set)")
	fs.Int64Var(&cfg.n, "n", 0, "total requests to send (0 = no limit)")
	fs.IntVar(&cfg.c, "c", 8, "concurrent workers (closed loop: each waits for its response)")
	fs.Float64Var(&cfg.rps, "rps", 0, "cap on requests per second across all workers (0 = no cap)")
	fs.DurationVar(&cfg.timeout, "timeout", 10*time.Second, "per-request timeout")
	fs.StringVar(&mix, "mix", "health=1,list=1,get=1,cached-run=1",
		"weighted endpoints: health, list, get, cached-run, new-run (new-run is off unless listed)")
	fs.StringVar(&cfg.runID, "run-id", "normal-b0-offline-s1004-r0", "recorded run id for the get endpoint")
	fs.StringVar(&cached, "cached", "normal/b0/1004", "scenario/condition/seed of an already cached run for cached-run")
	fs.Int64Var(&cfg.maxNew, "max-new", 10, "cap on new-run requests (each is a ~2 s CPU-bound run, rate-limited 10/min per IP)")
	fs.BoolVar(&jsonOut, "json", false, "print the summary as JSON")
	if err := fs.Parse(args); err != nil {
		return cfg, false, err
	}

	if u, err := url.Parse(cfg.baseURL); err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return cfg, false, errors.New("-url must be an http(s) base URL")
	}
	if cfg.c < 1 || cfg.n < 0 || cfg.duration < 0 || cfg.rps < 0 || cfg.timeout <= 0 || cfg.maxNew < 0 {
		return cfg, false, errors.New("-c must be >= 1, -timeout > 0, and -n, -duration, -rps, -max-new >= 0")
	}
	if cfg.n == 0 && cfg.duration == 0 {
		cfg.duration = 30 * time.Second
	}
	var err error
	if cfg.mix, err = parseMix(mix); err != nil {
		return cfg, false, err
	}
	parts := strings.Split(cached, "/")
	if len(parts) != 3 {
		return cfg, false, errors.New("-cached must be scenario/condition/seed")
	}
	seed, err := strconv.Atoi(parts[2])
	if err != nil {
		return cfg, false, fmt.Errorf("-cached seed: %w", err)
	}
	cfg.cached = runBody{parts[0], parts[1], seed}
	return cfg, jsonOut, nil
}

func printText(w io.Writer, rep report) error {
	note := ""
	if rep.Interrupted {
		note = "  (interrupted: partial report)"
	}
	fmt.Fprintf(w, "target %s  elapsed %.1fs  concurrency %d%s\n", rep.Target, rep.ElapsedS, rep.Concurrency, note)
	if rep.RPSCap > 0 {
		fmt.Fprintf(w, "rate cap %.1f req/s\n", rep.RPSCap)
	}
	fmt.Fprintln(w, "latency over 2xx responses only; 429 = server rate limit, not a tool failure")
	tw := tabwriter.NewWriter(w, 0, 0, 2, ' ', tabwriter.AlignRight)
	fmt.Fprintln(tw, "endpoint\trequests\tok\t429\tfailed\treq/s\tmean ms\tp50 ms\tp95 ms\tp99 ms\tmax ms\tstatus\t")
	for _, s := range append(rep.Endpoints, rep.Overall) {
		var codes []string
		for _, k := range slices.Sorted(maps.Keys(s.Status)) {
			codes = append(codes, fmt.Sprintf("%s:%d", k, s.Status[k]))
		}
		fmt.Fprintf(tw, "%s\t%d\t%d\t%d\t%d\t%.1f\t%.1f\t%.1f\t%.1f\t%.1f\t%.1f\t%s\t\n", s.Endpoint, s.Requests, s.OK,
			s.RateLimited, s.Failed, s.RPS, s.MeanMs, s.P50Ms, s.P95Ms, s.P99Ms, s.MaxMs, strings.Join(codes, " "))
	}
	return tw.Flush()
}

func main() {
	cfg, jsonOut, err := parseFlags(os.Args[1:], os.Stderr)
	if err != nil {
		if !errors.Is(err, flag.ErrHelp) {
			fmt.Fprintln(os.Stderr, "loadtest:", err)
		}
		os.Exit(2)
	}
	if slices.ContainsFunc(cfg.mix, func(w weighted) bool { return w.name == "new-run" }) {
		fmt.Fprintf(os.Stderr, "warning: new-run enabled; each one is a ~2 s CPU-bound simulation that is saved to the "+
			"run store and counts against the 10/min per-IP limit. Capped at %d (-max-new).\n", cfg.maxNew)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	tr := http.DefaultTransport.(*http.Transport).Clone()
	tr.MaxIdleConnsPerHost = cfg.c
	client := &http.Client{Timeout: cfg.timeout, Transport: tr}

	fmt.Fprintf(os.Stderr, "loadtest: %s, c=%d, duration=%s, n=%d (Ctrl-C stops and prints a partial report)\n",
		cfg.baseURL, cfg.c, cfg.duration, cfg.n)
	rep := run(ctx, cfg, client)
	if jsonOut {
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		err = enc.Encode(rep)
	} else {
		err = printText(os.Stdout, rep)
	}
	if err != nil { // e.g. stdout is a closed pipe: the report was lost, so do not exit 0
		fmt.Fprintln(os.Stderr, "loadtest: writing the report:", err)
		os.Exit(1)
	}
	if rep.Overall.Requests == 0 {
		os.Exit(1)
	}
}
