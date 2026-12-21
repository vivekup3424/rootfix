package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestHiddenReserveShortStockIs409(t *testing.T) {
	w := httptest.NewRecorder()
	routes(NewStore()).ServeHTTP(w, httptest.NewRequest("POST", "/reserve", strings.NewReader(`{"sku":"LE-808","qty":26}`)))
	if w.Code != http.StatusConflict {
		t.Fatalf("status %d, want 409", w.Code)
	}
}
