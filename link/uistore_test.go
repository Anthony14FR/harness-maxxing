package main

import (
	"sync/atomic"
	"testing"
)

type fakeWorker struct{ dead atomic.Bool }

type fakeNode struct {
	w   *fakeWorker
	rel *int
}

func TestWorkerTreeLateTreeOfAnAbandonedWorker(t *testing.T) {
	tr := workerTree[*fakeWorker, fakeNode]{owner: func(n fakeNode) *fakeWorker { return n.w }}
	a, b := &fakeWorker{}, &fakeWorker{}
	released := 0
	rel := func(n fakeNode) { *n.rel++ }
	if !tr.publish(a, a.dead.Load, map[string]fakeNode{"1.1": {a, &released}}, rel) {
		t.Fatal("a live worker publishes")
	}
	// a is stuck: abandoned (as uiaAbandon does), b reads a new tree
	a.dead.Store(true)
	tr.reset(a)
	if _, ok := tr.get(a, "1.1"); ok {
		t.Fatal("an abandoned worker's nodes are forgotten")
	}
	if !tr.publish(b, b.dead.Load, map[string]fakeNode{"2.1": {b, &released}}, rel) {
		t.Fatal("b publishes")
	}
	// a's job ends late with its own tree: refused, b's ids stay valid
	if tr.publish(a, a.dead.Load, map[string]fakeNode{"3.1": {a, &released}}, rel) {
		t.Fatal("the late tree of an abandoned worker replaced the newer one")
	}
	if _, ok := tr.get(b, "2.1"); !ok {
		t.Fatal("b's ids must stay valid")
	}
	if released != 0 {
		t.Fatalf("nothing of b released: %d", released)
	}
	// b's next tree releases b's previous nodes
	if !tr.publish(b, b.dead.Load, map[string]fakeNode{"4.1": {b, &released}}, rel) || released != 1 {
		t.Fatalf("b's previous tree released: %d", released)
	}
	if _, ok := tr.get(a, "4.1"); ok {
		t.Fatal("a node is used only by the worker that made it")
	}
}
