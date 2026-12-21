package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// The /reserve response is a contract with orders: it must carry reserved_qty.
func TestHiddenReserveContract(t *testing.T) {
	w := httptest.NewRecorder()
	routes(NewStore()).ServeHTTP(w, httptest.NewRequest("POST", "/reserve", strings.NewReader(`{"sku":"KB-101","qty":2}`)))
	if w.Code != http.StatusOK {
		t.Fatalf("status %d", w.Code)
	}
	var body map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if body["reserved_qty"] != float64(2) {
		t.Fatalf("want reserved_qty=2 in %v", body)
	}
}
