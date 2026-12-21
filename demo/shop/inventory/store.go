package main

import (
	"errors"
	"sort"
	"sync"
)

var (
	ErrUnknownSKU        = errors.New("unknown sku")
	ErrInsufficientStock = errors.New("insufficient stock")
)

type Item struct {
	SKU       string `json:"sku"`
	Name      string `json:"name"`
	UnitPrice string `json:"unit_price"` // decimal string, USD
	Stock     int    `json:"stock"`
}

type Reservation struct {
	SKU       string
	Qty       int
	Remaining int
}

type Store struct {
	mu    sync.Mutex
	items map[string]*Item
}

func NewStore() *Store {
	s := &Store{items: map[string]*Item{}}
	for _, it := range []Item{
		{"KB-101", "Mechanical keyboard", "89.00", 100000},
		{"MS-202", "Wireless mouse", "24.50", 100000},
		{"HD-303", "USB-C hub", "39.99", 100000},
		{"MN-404", "27in monitor", "279.00", 100000},
		{"CB-505", "Braided cable", "9.99", 100000},
		{"DK-606", "Standing desk", "449.00", 100000},
		{"LT-707", "Desk lamp", "34.25", 100000},
		{"LE-808", "Limited edition keycaps", "149.00", 25},
	} {
		it := it
		s.items[it.SKU] = &it
	}
	return s
}

// Lookup returns the items for skus (duplicates collapsed) and the skus it
// doesn't know.
func (s *Store) Lookup(skus []string) (found []Item, missing []string) {
	skus = append([]string(nil), skus...)
	sort.Strings(skus)
	s.mu.Lock()
	defer s.mu.Unlock()
	for i := range skus {
		// Keep the last of each run of equal skus.
		if i == len(skus)-1 || skus[i] != skus[i+1] {
			if it, ok := s.items[skus[i]]; ok {
				found = append(found, *it)
			} else {
				missing = append(missing, skus[i])
			}
		}
	}
	return found, missing
}

func (s *Store) Reserve(sku string, qty int) (*Reservation, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	it, ok := s.items[sku]
	if !ok {
		return nil, ErrUnknownSKU
	}
	if it.Stock < qty {
		return nil, ErrInsufficientStock
	}
	it.Stock -= qty
	return &Reservation{SKU: sku, Qty: qty, Remaining: it.Stock}, nil
}

func (s *Store) Release(sku string, qty int) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	it, ok := s.items[sku]
	if !ok {
		return 0, ErrUnknownSKU
	}
	it.Stock += qty
	return it.Stock, nil
}
