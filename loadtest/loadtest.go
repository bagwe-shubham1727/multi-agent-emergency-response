package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"math/rand/v2"
	"net"
	"net/http"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// endpointNames is also the report order.
var endpointNames = []string{"health", "list", "get", "cached-run", "new-run"}

type weighted struct {
	name   string
	weight int
}

// parseMix reads "health=4,list=2,get" (a bare name means weight 1).
func parseMix(s string) ([]weighted, error) {
	var mix []weighted
	seen := map[string]bool{}
	for part := range strings.SplitSeq(s, ",") {
		name, w, hasWeight := strings.Cut(strings.TrimSpace(part), "=")
		if !slices.Contains(endpointNames, name) {
			return nil, fmt.Errorf("unknown endpoint %q in -mix (want %s)", name, strings.Join(endpointNames, ", "))
		}
		if seen[name] {
			return nil, fmt.Errorf("endpoint %q listed twice in -mix", name)
		}
		seen[name] = true
		weight := 1
		if hasWeight {
			var err error
			if weight, err = strconv.Atoi(w); err != nil || weight < 0 {
				return nil, fmt.Errorf("bad weight %q for %s in -mix", w, name)
			}
		}
		if weight > 0 {
			mix = append(mix, weighted{name, weight})
		}
	}
	if len(mix) == 0 {
		return nil, errors.New("-mix has no endpoint with weight > 0")
	}
	return mix, nil
}

type picker struct {
	names []string
	cum   []int // cumulative weights
}

// newPicker returns nil when nothing is left after dropping skip.
func newPicker(mix []weighted, skip string) *picker {
	p := &picker{}
	total := 0
	for _, w := range mix {
		if w.name != skip {
			total += w.weight
			p.names, p.cum = append(p.names, w.name), append(p.cum, total)
		}
	}
	if total == 0 {
		return nil
	}
	return p
}

func (p *picker) pick(r *rand.Rand) string {
	i, _ := slices.BinarySearch(p.cum, r.IntN(p.cum[len(p.cum)-1])+1)
	return p.names[i]
}

type runBody struct {
	Scenario  string `json:"scenario"`
	Condition string `json:"condition"`
	Seed      int    `json:"seed"`
}

type config struct {
	baseURL  string
	duration time.Duration // 0 = no time limit
	n        int64         // total requests; 0 = no count limit
	c        int
	rps      float64 // 0 = no rate cap
	timeout  time.Duration
	mix      []weighted
	runID    string  // for "get"
	cached   runBody // for "cached-run"; "new-run" reuses scenario/condition with fresh seeds
	maxNew   int64   // cap on new-run requests
}

func (cfg *config) request(ctx context.Context, name string, seed int) (*http.Request, error) {
	base := strings.TrimRight(cfg.baseURL, "/")
	get := func(path string) (*http.Request, error) {
		return http.NewRequestWithContext(ctx, http.MethodGet, base+path, nil)
	}
	post := func(b runBody) (*http.Request, error) {
		body, err := json.Marshal(b)
		if err != nil {
			return nil, err
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/api/runs", bytes.NewReader(body))
		if err == nil {
			req.Header.Set("Content-Type", "application/json")
		}
		return req, err
	}
	switch name {
	case "health":
		return get("/api/health")
	case "list":
		return get("/api/runs?limit=100")
	case "get":
		return get("/api/runs/" + url.PathEscape(cfg.runID))
	case "cached-run":
		return post(cfg.cached)
	case "new-run":
		return post(runBody{cfg.cached.Scenario, cfg.cached.Condition, seed})
	}
	return nil, fmt.Errorf("unknown endpoint %q", name)
}

type tally struct {
	ok                            []time.Duration // latencies of 2xx responses only
	status                        map[string]int64
	requests, rateLimited, failed int64
}

type recorder struct {
	mu sync.Mutex
	by map[string]*tally
}

func (rec *recorder) add(name string, code int, d time.Duration, err error) {
	key := strconv.Itoa(code)
	if err != nil {
		key = "transport-error"
		if ne := net.Error(nil); errors.As(err, &ne) && ne.Timeout() {
			key = "timeout"
		}
	}
	rec.mu.Lock()
	defer rec.mu.Unlock()
	t := rec.by[name]
	if t == nil {
		t = &tally{status: map[string]int64{}}
		rec.by[name] = t
	}
	t.requests++
	t.status[key]++
	switch {
	case err == nil && code/100 == 2:
		t.ok = append(t.ok, d)
	case err == nil && code == http.StatusTooManyRequests:
		t.rateLimited++ // the server's limiter working, not a failure
	default:
		t.failed++
	}
}

type summary struct {
	Endpoint    string           `json:"endpoint"`
	Requests    int64            `json:"requests"`
	OK          int64            `json:"ok"`
	RateLimited int64            `json:"rate_limited_429"`
	Failed      int64            `json:"failed"`
	Status      map[string]int64 `json:"status"`
	RPS         float64          `json:"throughput_rps"`
	MeanMs      float64          `json:"mean_ms"`
	P50Ms       float64          `json:"p50_ms"`
	P95Ms       float64          `json:"p95_ms"`
	P99Ms       float64          `json:"p99_ms"`
	MaxMs       float64          `json:"max_ms"`
}

type report struct {
	Target      string    `json:"target"`
	StartedAt   time.Time `json:"started_at"`
	ElapsedS    float64   `json:"elapsed_s"`
	Concurrency int       `json:"concurrency"`
	RPSCap      float64   `json:"rps_cap,omitempty"`
	Interrupted bool      `json:"interrupted"`
	Endpoints   []summary `json:"endpoints"`
	Overall     summary   `json:"overall"`
}

// percentile is the nearest-rank percentile: the smallest sample with at least p% of samples <= it.
func percentile(sorted []time.Duration, p float64) time.Duration {
	if len(sorted) == 0 {
		return 0
	}
	i := int(math.Ceil(p/100*float64(len(sorted)))) - 1
	return sorted[max(0, min(i, len(sorted)-1))]
}

func ms(d time.Duration) float64 { return float64(d.Microseconds()) / 1000 }

func summarize(name string, t *tally, elapsed time.Duration) summary {
	d := slices.Clone(t.ok)
	slices.Sort(d)
	s := summary{Endpoint: name, Requests: t.requests, OK: int64(len(d)), RateLimited: t.rateLimited,
		Failed: t.failed, Status: t.status, RPS: float64(t.requests) / elapsed.Seconds()}
	if len(d) > 0 {
		var sum time.Duration
		for _, x := range d {
			sum += x
		}
		s.MeanMs = ms(sum / time.Duration(len(d)))
		s.P50Ms, s.P95Ms, s.P99Ms = ms(percentile(d, 50)), ms(percentile(d, 95)), ms(percentile(d, 99))
		s.MaxMs = ms(d[len(d)-1])
	}
	return s
}

func do(ctx context.Context, client *http.Client, cfg *config, name string, seed int) (int, time.Duration, error) {
	req, err := cfg.request(ctx, name, seed)
	if err != nil {
		return 0, 0, err
	}
	t0 := time.Now()
	resp, err := client.Do(req)
	if err != nil {
		return 0, time.Since(t0), err
	}
	_, err = io.Copy(io.Discard, resp.Body) // full body counts toward latency and lets the connection be reused
	resp.Body.Close()
	return resp.StatusCode, time.Since(t0), err
}

// run drives cfg.c closed-loop workers until ctx is done, cfg.duration passes or cfg.n requests are sent.
// Requests cut off by that stop are dropped, not counted as errors.
func run(ctx context.Context, cfg config, client *http.Client) report {
	parent := ctx
	if cfg.duration > 0 {
		var cancel context.CancelFunc
		ctx, cancel = context.WithTimeout(ctx, cfg.duration)
		defer cancel()
	}
	full, noNew := newPicker(cfg.mix, ""), newPicker(cfg.mix, "new-run")
	rec := &recorder{by: map[string]*tally{}}
	var issued, newSent atomic.Int64
	seedBase := rand.IntN(900_000)

	// shortcut: a ticker caps the rate but is not coordinated-omission corrected; with the cap on,
	// latency is measured from send time, not from the scheduled time.
	var tokens <-chan time.Time
	if cfg.rps > 0 {
		t := time.NewTicker(time.Duration(float64(time.Second) / cfg.rps))
		defer t.Stop()
		tokens = t.C
	}

	start := time.Now()
	var wg sync.WaitGroup
	for w := range cfg.c {
		wg.Go(func() {
			r := rand.New(rand.NewPCG(uint64(start.UnixNano()), uint64(w)))
			for ctx.Err() == nil {
				if cfg.n > 0 && issued.Add(1) > cfg.n {
					return
				}
				if tokens != nil {
					select {
					case <-ctx.Done():
						return
					case <-tokens:
					}
				}
				name, seed := full.pick(r), 0
				if name == "new-run" {
					if k := newSent.Add(1); k <= cfg.maxNew {
						seed = 100_000 + (seedBase+int(k))%900_000 // fresh seeds within the API's 1..999999
					} else if noNew == nil {
						return
					} else {
						name = noNew.pick(r)
					}
				}
				code, d, err := do(ctx, client, &cfg, name, seed)
				if ctx.Err() != nil {
					return
				}
				rec.add(name, code, d, err)
			}
		})
	}
	wg.Wait()
	elapsed := time.Since(start)

	rep := report{Target: cfg.baseURL, StartedAt: start, ElapsedS: elapsed.Seconds(), Concurrency: cfg.c,
		RPSCap: cfg.rps, Interrupted: parent.Err() != nil}
	all := &tally{status: map[string]int64{}}
	for _, name := range endpointNames {
		t := rec.by[name]
		if t == nil {
			continue
		}
		rep.Endpoints = append(rep.Endpoints, summarize(name, t, elapsed))
		all.ok = append(all.ok, t.ok...)
		all.requests, all.rateLimited, all.failed = all.requests+t.requests, all.rateLimited+t.rateLimited, all.failed+t.failed
		for k, v := range t.status {
			all.status[k] += v
		}
	}
	rep.Overall = summarize("overall", all, elapsed)
	return rep
}
