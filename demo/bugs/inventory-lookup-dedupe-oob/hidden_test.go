package main

import "testing"

func TestHiddenLookup(t *testing.T) {
	s := NewStore()
	found, missing := s.Lookup([]string{"MS-202", "KB-101", "MS-202"})
	if len(found) != 2 || len(missing) != 0 {
		t.Fatalf("found=%v missing=%v", found, missing)
	}
	found, missing = s.Lookup([]string{"NOPE"})
	if len(found) != 0 || len(missing) != 1 {
		t.Fatalf("found=%v missing=%v", found, missing)
	}
	if found, _ = s.Lookup(nil); len(found) != 0 {
		t.Fatalf("found=%v", found)
	}
}
