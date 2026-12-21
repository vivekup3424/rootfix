package main

import (
	"errors"
	"testing"
)

func TestReserveAndRelease(t *testing.T) {
	s := NewStore()
	res, err := s.Reserve("KB-101", 3)
	if err != nil || res.Qty != 3 || res.Remaining != 99997 {
		t.Fatalf("reserve = %+v, %v", res, err)
	}
	if left, err := s.Release("KB-101", 3); err != nil || left != 100000 {
		t.Fatalf("release = %d, %v", left, err)
	}
}

func TestReserveErrors(t *testing.T) {
	s := NewStore()
	if _, err := s.Reserve("NOPE", 1); !errors.Is(err, ErrUnknownSKU) {
		t.Fatalf("want ErrUnknownSKU, got %v", err)
	}
	if _, err := s.Reserve("LE-808", 26); !errors.Is(err, ErrInsufficientStock) {
		t.Fatalf("want ErrInsufficientStock, got %v", err)
	}
}
