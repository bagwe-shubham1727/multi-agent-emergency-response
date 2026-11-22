package main

import (
	"context"
	"encoding/json"
	"io"
	"math/rand/v2"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"
)

func TestPercentileNearestRank(t *testing.T) {
	var d []time.Duration
	for i := 1; i <= 100; i++ {
		d = append(d, time.Duration(i)*time.Millisecond)
	}
	for p, want := range map[float64]int{50: 50, 95: 95, 99: 99, 100: 100, 0: 1, 99.5: 100} {
		if got := percentile(d, p); got != time.Duration(want)*time.Millisecond {
			t.Errorf("p%v = %v, want %dms", p, got, want)
		}
	}
	ten := d[:10] // 1..10 ms
	if got := percentile(ten, 95); got != 10*time.Millisecond {
		t.Errorf("p95 of 10 samples = %v, want 10ms", got)
	}
	if got := percentile(ten, 50); got != 5*time.Millisecond {
		t.Errorf("p50 of 10 samples = %v, want 5ms", got)
	}
	if got := percentile(nil, 50); got != 0 {
		t.Errorf("empty = %v", got)
	}

	s := summarize("x", &tally{ok: []time.Duration{3 * time.Millisecond, time.Millisecond, 2 * time.Millisecond}, requests: 4}, 2*time.Second)
	if s.MeanMs != 2 || s.P50Ms != 2 || s.MaxMs != 3 || s.RPS != 2 || s.OK != 3 {
		t.Errorf("summarize = %+v", s)
	}
}

func TestParseMix(t *testing.T) {
	mix, err := parseMix("health=3, list ,get=0,cached-run=2")
	if err != nil {
		t.Fatal(err)
	}
	want := []weighted{{"health", 3}, {"list", 1}, {"cached-run", 2}}
	if len(mix) != len(want) {
		t.Fatalf("mix = %v", mix)
	}
	for i := range want {
		if mix[i] != want[i] {
			t.Fatalf("mix = %v, want %v", mix, want)
		}
	}
	for _, bad := range []string{"", "bogus=1", "health=-1", "health=x", "health=0", "health,health"} {
		if _, err := parseMix(bad); err == nil {
			t.Errorf("parseMix(%q) accepted", bad)
		}
	}
}

func TestPickerFollowsWeights(t *testing.T) {
	p := newPicker([]weighted{{"health", 6}, {"list", 3}, {"new-run", 1}}, "")
	r := rand.New(rand.NewPCG(1, 2))
	counts := map[string]int{}
	const n = 100_000
	for range n {
		counts[p.pick(r)]++
	}
	for name, share := range map[string]float64{"health": 0.6, "list": 0.3, "new-run": 0.1} {
		if got := float64(counts[name]) / n; got < share-0.01 || got > share+0.01 {
			t.Errorf("%s share = %.3f, want %.1f", name, got, share)
		}
	}
	if q := newPicker([]weighted{{"new-run", 1}}, "new-run"); q != nil {
		t.Error("picker with nothing left should be nil")
	}
}

func TestRequestsHitTheRightEndpoints(t *testing.T) {
	type seen struct{ method, path, body string }
	var mu sync.Mutex
	got := map[string]seen{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b, _ := io.ReadAll(r.Body)
		mu.Lock()
		got[r.Method+" "+r.URL.RequestURI()] = seen{r.Method, r.URL.RequestURI(), string(b)}
		mu.Unlock()
	}))
	defer srv.Close()

	cfg := config{baseURL: srv.URL + "/", runID: "normal-b0-offline-s1004-r0", cached: runBody{"normal", "b0", 1004}}
	for _, name := range endpointNames {
		code, _, err := do(context.Background(), srv.Client(), &cfg, name, 4242)
		if err != nil || code != 200 {
			t.Fatalf("%s: %d %v", name, code, err)
		}
	}
	for _, key := range []string{"GET /api/health", "GET /api/runs?limit=100", "GET /api/runs/normal-b0-offline-s1004-r0", "POST /api/runs"} {
		if _, ok := got[key]; !ok {
			t.Errorf("missing %s (got %v)", key, got)
		}
	}
	// endpointNames ends with new-run, so the last POST body is the fresh-seed one
	var b runBody
	if err := json.Unmarshal([]byte(got["POST /api/runs"].body), &b); err != nil || b != (runBody{"normal", "b0", 4242}) {
		t.Errorf("last POST body = %q (%v)", got["POST /api/runs"].body, err)
	}
}

func TestRateLimitIsCountedSeparately(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == http.MethodPost:
			w.Header().Set("Retry-After", "60")
			w.WriteHeader(http.StatusTooManyRequests)
		case r.URL.Path == "/api/runs":
			w.WriteHeader(http.StatusServiceUnavailable)
		default:
			w.Write([]byte(`{"status":"ok"}`))
		}
	}))
	defer srv.Close()

	mix, _ := parseMix("health,list,cached-run")
	rep := run(context.Background(), config{baseURL: srv.URL, n: 60, c: 4, mix: mix, cached: runBody{"normal", "b0", 1}}, srv.Client())
	o := rep.Overall
	if o.Requests != 60 || o.OK+o.RateLimited+o.Failed != 60 || rep.Interrupted {
		t.Fatalf("overall = %+v", o)
	}
	for _, s := range rep.Endpoints {
		switch s.Endpoint {
		case "health":
			if s.OK != s.Requests || s.Failed != 0 || s.RateLimited != 0 {
				t.Errorf("health = %+v", s)
			}
		case "cached-run":
			if s.RateLimited != s.Requests || s.Failed != 0 || s.OK != 0 || s.Status["429"] != s.Requests || s.P99Ms != 0 {
				t.Errorf("cached-run = %+v", s)
			}
		case "list":
			if s.Failed != s.Requests || s.Status["503"] != s.Requests {
				t.Errorf("list = %+v", s)
			}
		}
	}
	if o.RateLimited == 0 || o.Failed == 0 || o.OK == 0 {
		t.Errorf("expected all three outcomes in 60 requests: %+v", o)
	}
}

func TestNewRunIsCapped(t *testing.T) {
	var mu sync.Mutex
	seeds := map[int]bool{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var b runBody
		json.NewDecoder(r.Body).Decode(&b)
		mu.Lock()
		seeds[b.Seed] = true
		mu.Unlock()
	}))
	defer srv.Close()

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second) // safety net only
	defer cancel()
	mix, _ := parseMix("new-run")
	rep := run(ctx, config{baseURL: srv.URL, c: 4, mix: mix, maxNew: 3, cached: runBody{"normal", "b0", 1}}, srv.Client())
	if rep.Overall.Requests != 3 || len(seeds) != 3 || rep.Interrupted {
		t.Fatalf("sent %d new runs with seeds %v, want 3 distinct", rep.Overall.Requests, seeds)
	}
	for s := range seeds {
		if s < 1 || s > 999_999 {
			t.Errorf("seed %d outside the API's range", s)
		}
	}
}

func TestCancellationGivesPartialReport(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/runs" {
			<-r.Context().Done() // a request that never finishes on its own
			return
		}
		time.Sleep(time.Millisecond)
	}))
	defer srv.Close()

	ctx, cancel := context.WithCancel(context.Background())
	time.AfterFunc(200*time.Millisecond, cancel) // stands in for Ctrl-C
	mix, _ := parseMix("health=3,list=1")
	t0 := time.Now()
	rep := run(ctx, config{baseURL: srv.URL, c: 4, mix: mix, timeout: time.Minute}, srv.Client())
	if took := time.Since(t0); took > 2*time.Second {
		t.Fatalf("run took %v after cancel", took)
	}
	if !rep.Interrupted || rep.Overall.OK == 0 || rep.Overall.Failed != 0 {
		t.Fatalf("report = %+v", rep.Overall)
	}
	for _, s := range rep.Endpoints {
		if s.Endpoint == "list" {
			t.Errorf("aborted list requests should be dropped, got %+v", s)
		}
	}
}

func TestDurationStopsTheRun(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}))
	defer srv.Close()
	mix, _ := parseMix("health")
	rep := run(context.Background(), config{baseURL: srv.URL, c: 2, duration: 150 * time.Millisecond, rps: 100, mix: mix}, srv.Client())
	// rate cap 100/s for 0.15 s: about 15 requests, never hundreds
	if rep.Interrupted || rep.Overall.Requests == 0 || rep.Overall.Requests > 25 || rep.ElapsedS > 1 {
		t.Fatalf("requests=%d elapsed=%.2fs interrupted=%v", rep.Overall.Requests, rep.ElapsedS, rep.Interrupted)
	}
}

func TestParseFlags(t *testing.T) {
	cfg, jsonOut, err := parseFlags([]string{"-url", "http://127.0.0.1:8765", "-json"}, io.Discard)
	if err != nil || !jsonOut || cfg.duration != 30*time.Second || cfg.cached != (runBody{"normal", "b0", 1004}) || len(cfg.mix) != 4 {
		t.Fatalf("defaults: %+v %v %v", cfg, jsonOut, err)
	}
	if cfg, _, _ := parseFlags([]string{"-url", "http://x", "-n", "50"}, io.Discard); cfg.duration != 0 {
		t.Errorf("-n alone should not add a time limit, got %v", cfg.duration)
	}
	for _, bad := range [][]string{{}, {"-url", "ftp://x"}, {"-url", "http://x", "-c", "0"}, {"-url", "http://x", "-cached", "a/b"}} {
		if _, _, err := parseFlags(bad, io.Discard); err == nil {
			t.Errorf("parseFlags(%v) accepted", bad)
		}
	}
}
