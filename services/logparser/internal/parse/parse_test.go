package parse

import (
	"fmt"
	"testing"
	"time"
)

const pyTrace = `Traceback (most recent call last):
  File "/srv/orders/api.py", line 88, in create_order
    reserve(item_id, qty)
  File "/srv/orders/inventory_client.py", line %d, in reserve
    return resp.json()["reserved_qty"]
KeyError: 'reserved_qty'`

func TestNormalize(t *testing.T) {
	got := Normalize(`user 42 at 10.0.0.1:5432 id=3f2b1c9e-8d7a-4b6c-9e1f-0a2b3c4d5e6f "x" 0xdeadbeef`)
	want := `user <num> at <ip> id=<uuid> <str> <hex>`
	if got != want {
		t.Fatalf("got %q want %q", got, want)
	}
}

func TestPythonTraceback(t *testing.T) {
	p := Parse(RawEvent{Service: "orders", Level: "error", Message: fmt.Sprintf(pyTrace, 12)})
	if p.ExcType != "KeyError" {
		t.Fatalf("exc_type = %q", p.ExcType)
	}
	if len(p.Frames) != 2 || p.Frames[1].Func != "reserve" || p.Frames[1].Line != 12 {
		t.Fatalf("frames = %+v", p.Frames)
	}
	if p.Template != "KeyError: <str>" || p.Level != "ERROR" {
		t.Fatalf("template=%q level=%q", p.Template, p.Level)
	}
}

func TestFingerprintStableAcrossLineShift(t *testing.T) {
	a := Parse(RawEvent{Service: "orders", Message: fmt.Sprintf(pyTrace, 12)})
	b := Parse(RawEvent{Service: "orders", Message: fmt.Sprintf(pyTrace, 19)})
	if a.Fingerprint != b.Fingerprint {
		t.Fatal("line-number change should not change fingerprint")
	}
	c := Parse(RawEvent{Service: "payments", Message: fmt.Sprintf(pyTrace, 12)})
	if a.Fingerprint == c.Fingerprint {
		t.Fatal("different service should change fingerprint")
	}
}

func TestGoPanic(t *testing.T) {
	msg := "panic: runtime error: index out of range [3] with length 3\n\ngoroutine 1 [running]:\nmain.lookup(...)\n\t/srv/inv/main.go:21 +0x1d\nmain.main()\n\t/srv/inv/main.go:9 +0x18"
	p := Parse(RawEvent{Service: "inventory", Message: msg})
	if p.ExcType != "panic" || len(p.Frames) != 2 || p.Frames[1].Func != "main.lookup" {
		t.Fatalf("got %+v", p)
	}
}

func TestDeduper(t *testing.T) {
	d := NewDeduper(time.Minute)
	t0 := time.Unix(0, 0)
	p := Parse(RawEvent{Service: "orders", Message: "KeyError: 'a'"})
	if _, ok := d.Observe(p, t0); !ok {
		t.Fatal("first should emit")
	}
	for i := 0; i < 99; i++ {
		if _, ok := d.Observe(p, t0); ok {
			t.Fatal("repeat should be suppressed")
		}
	}
	if r := d.Flush(t0.Add(30 * time.Second)); len(r) != 0 {
		t.Fatal("window still open")
	}
	r := d.Flush(t0.Add(time.Minute))
	if len(r) != 1 || r[0].Count != 100 || r[0].Kind != "rollup" {
		t.Fatalf("rollup = %+v", r)
	}
	if d.Len() != 0 {
		t.Fatal("window should be cleared")
	}
}

func BenchmarkParse(b *testing.B) {
	ev := RawEvent{Service: "orders", Message: fmt.Sprintf(pyTrace, 12)}
	for i := 0; i < b.N; i++ {
		Parse(ev)
	}
}
