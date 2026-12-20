package main

// workerTree keeps the elements of the latest element tree of Windows (ax_windows.go), each made on the thread of a
// UI Automation worker (uia_windows.go) and usable only there. A worker stuck in a call is abandoned and replaced;
// when its job ends later, the tree it built must never replace the newer worker's (whose ids Claude now holds).
// Kept free of build tags so it is tested on every platform.

import "sync"

type workerTree[W comparable, N any] struct {
	mu    sync.Mutex
	gen   int
	nodes map[string]N
	owner func(N) W // the worker that made a node
}

// next is the number of the next tree.
func (t *workerTree[W, N]) next() int {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.gen++
	return t.gen
}

// publish keeps nodes, made by w, as the latest tree, and releases (release, on w's thread: the caller's) the nodes
// of the previous tree that w made. dead tells whether w was abandoned: checked under the lock that reset takes, so a
// late tree of an abandoned worker is refused (false: the caller releases its own nodes), never published over a
// newer one.
func (t *workerTree[W, N]) publish(w W, dead func() bool, nodes map[string]N, release func(N)) bool {
	t.mu.Lock()
	defer t.mu.Unlock()
	if dead() {
		return false
	}
	for _, n := range t.nodes {
		if t.owner(n) == w {
			release(n)
		}
	}
	t.nodes = nodes
	return true
}

// reset forgets the nodes of an abandoned worker (not released: its thread may still be stuck in a call).
func (t *workerTree[W, N]) reset(w W) {
	t.mu.Lock()
	defer t.mu.Unlock()
	for id, n := range t.nodes {
		if t.owner(n) == w {
			delete(t.nodes, id)
		}
	}
}

// get is the node id of the latest tree, only when the worker w made it.
func (t *workerTree[W, N]) get(w W, id string) (N, bool) {
	t.mu.Lock()
	defer t.mu.Unlock()
	n, ok := t.nodes[id]
	return n, ok && t.owner(n) == w
}
