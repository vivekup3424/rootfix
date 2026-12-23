// goextract prints the symbols, references and HTTP routes of every Go package
// under a root directory as JSON, for the knowledge graph.
//
// It uses go/ast only (no type checking), so it works on any checkout without
// building it. References are resolved by name within a package: calls to
// package-level funcs, uses of package-level types/vars/consts, and method
// calls whose method name is unique in the package.
//
// Closures are symbols too, named the way the Go runtime names them in stack
// traces (routes.func3, middleware.func1.1).
package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

type Symbol struct {
	ID     string `json:"id"`
	File   string `json:"file"`
	Name   string `json:"name"`
	Kind   string `json:"kind"` // function | method | closure | type | var | const
	Start  int    `json:"start"`
	End    int    `json:"end"`
	Parent string `json:"parent,omitempty"`
}

type Ref struct {
	Src  string `json:"src"`
	Dst  string `json:"dst"`
	Kind string `json:"kind"` // calls | uses
}

type Route struct {
	Handler string `json:"handler"`
	Method  string `json:"method"`
	Path    string `json:"path"`
}

type Out struct {
	Symbols []Symbol `json:"symbols"`
	Refs    []Ref    `json:"refs"`
	Routes  []Route  `json:"routes"`
}

type pkg struct {
	fset    *token.FileSet
	out     *Out
	byName  map[string]string   // package-level name -> symbol id
	kind    map[string]string   // symbol id -> kind
	methods map[string][]string // bare method name -> symbol ids
	seen    map[Ref]bool
}

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: goextract <root>")
		os.Exit(2)
	}
	root := os.Args[1]
	dirs := map[string][]string{}
	_ = filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if d.IsDir() && (strings.HasPrefix(d.Name(), ".") && p != root || d.Name() == "vendor" || d.Name() == "node_modules") {
			return filepath.SkipDir
		}
		if !d.IsDir() && strings.HasSuffix(p, ".go") {
			dirs[filepath.Dir(p)] = append(dirs[filepath.Dir(p)], p)
		}
		return nil
	})
	out := &Out{Symbols: []Symbol{}, Refs: []Ref{}, Routes: []Route{}}
	names := make([]string, 0, len(dirs))
	for d := range dirs {
		names = append(names, d)
	}
	sort.Strings(names)
	for _, d := range names {
		sort.Strings(dirs[d])
		extract(root, dirs[d], out)
	}
	_ = json.NewEncoder(os.Stdout).Encode(out)
}

func recvName(fd *ast.FuncDecl) string {
	if fd.Recv == nil || len(fd.Recv.List) == 0 {
		return ""
	}
	t := fd.Recv.List[0].Type
	for {
		switch x := t.(type) {
		case *ast.StarExpr:
			t = x.X
		case *ast.IndexExpr: // generic receiver
			t = x.X
		case *ast.Ident:
			return x.Name
		default:
			return ""
		}
	}
}

func extract(root string, paths []string, out *Out) {
	p := &pkg{fset: token.NewFileSet(), out: out, byName: map[string]string{}, kind: map[string]string{},
		methods: map[string][]string{}, seen: map[Ref]bool{}}
	type parsed struct {
		rel string
		f   *ast.File
	}
	var files []parsed
	for _, path := range paths {
		f, err := parser.ParseFile(p.fset, path, nil, parser.ParseComments)
		if err != nil {
			fmt.Fprintln(os.Stderr, "goextract: skip", path, err)
			continue
		}
		rel, _ := filepath.Rel(root, path)
		files = append(files, parsed{filepath.ToSlash(rel), f})
	}
	line := func(pos token.Pos) int { return p.fset.Position(pos).Line }
	add := func(file, name, kind string, start, end token.Pos, parent string) string {
		id := file + "::" + name
		out.Symbols = append(out.Symbols, Symbol{ID: id, File: file, Name: name, Kind: kind, Start: line(start), End: line(end), Parent: parent})
		p.kind[id] = kind
		return id
	}
	docStart := func(doc *ast.CommentGroup, pos token.Pos) token.Pos {
		if doc != nil {
			return doc.Pos()
		}
		return pos
	}

	// Pass 1: package-level symbols.
	for _, pf := range files {
		for _, decl := range pf.f.Decls {
			switch d := decl.(type) {
			case *ast.FuncDecl:
				if recv := recvName(d); recv != "" {
					id := add(pf.rel, recv+"."+d.Name.Name, "method", docStart(d.Doc, d.Pos()), d.End(), "")
					p.methods[d.Name.Name] = append(p.methods[d.Name.Name], id)
				} else {
					p.byName[d.Name.Name] = add(pf.rel, d.Name.Name, "function", docStart(d.Doc, d.Pos()), d.End(), "")
				}
			case *ast.GenDecl:
				for _, spec := range d.Specs {
					switch s := spec.(type) {
					case *ast.TypeSpec:
						start := docStart(s.Doc, s.Pos())
						if len(d.Specs) == 1 {
							start = docStart(d.Doc, d.Pos())
						}
						p.byName[s.Name.Name] = add(pf.rel, s.Name.Name, "type", start, s.End(), "")
					case *ast.ValueSpec:
						kind := "var"
						if d.Tok == token.CONST {
							kind = "const"
						}
						for _, n := range s.Names {
							if n.Name != "_" {
								p.byName[n.Name] = add(pf.rel, n.Name, kind, docStart(s.Doc, s.Pos()), s.End(), "")
							}
						}
					}
				}
			}
		}
	}

	// Pass 2: references, closures and routes.
	for _, pf := range files {
		for _, decl := range pf.f.Decls {
			switch d := decl.(type) {
			case *ast.FuncDecl:
				name := d.Name.Name
				if recv := recvName(d); recv != "" {
					name = recv + "." + name
				}
				w := &walker{p: p, file: pf.rel, f: pf.f, id: pf.rel + "::" + name, name: name, decl: true}
				if d.Recv != nil {
					w.walk(d.Recv)
				}
				w.walk(d.Type)
				if d.Body != nil {
					w.walk(d.Body)
				}
			case *ast.GenDecl:
				for _, spec := range d.Specs {
					switch s := spec.(type) {
					case *ast.TypeSpec:
						w := &walker{p: p, file: pf.rel, f: pf.f, id: pf.rel + "::" + s.Name.Name, name: s.Name.Name, decl: true}
						w.walk(s.Type)
					case *ast.ValueSpec:
						for _, n := range s.Names {
							if n.Name == "_" {
								continue
							}
							w := &walker{p: p, file: pf.rel, f: pf.f, id: pf.rel + "::" + n.Name, name: n.Name, decl: true}
							if s.Type != nil {
								w.walk(s.Type)
							}
							for _, v := range s.Values {
								w.walk(v)
							}
						}
					}
				}
			}
		}
	}
}

// walker visits the body of one symbol; a func literal gets its own walker.
type walker struct {
	p        *pkg
	file     string
	f        *ast.File
	id, name string
	decl     bool // a declared func (closures: name.funcN) vs a closure (name.N)
	closures int
}

func (w *walker) ref(dst, kind string) {
	r := Ref{Src: w.id, Dst: dst, Kind: kind}
	if dst == "" || dst == w.id || w.p.seen[r] {
		return
	}
	w.p.seen[r] = true
	w.p.out.Refs = append(w.p.out.Refs, r)
}

// resolve returns the package-level symbol an identifier refers to, or "".
func (w *walker) resolve(id *ast.Ident) string {
	// The parser resolves identifiers within a file: a non-nil Obj that is not
	// the file-scope object is a local (parameter, variable, label).
	if id.Obj != nil && w.f.Scope.Lookup(id.Name) != id.Obj {
		return ""
	}
	return w.p.byName[id.Name]
}

// mayBeLocalType reports whether a method receiver expression could have a
// type from this package: a plain variable, unless it is declared with a
// qualified type (w http.ResponseWriter). Chains like resp.Body.Close() are out.
func (w *walker) mayBeLocalType(x ast.Expr) bool {
	id, ok := x.(*ast.Ident)
	if !ok {
		return false
	}
	if id.Obj == nil {
		return true
	}
	if f, ok := id.Obj.Decl.(*ast.Field); ok {
		t := f.Type
		if star, ok := t.(*ast.StarExpr); ok {
			t = star.X
		}
		if _, qualified := t.(*ast.SelectorExpr); qualified {
			return false
		}
	}
	return true
}

func (w *walker) closure(lit *ast.FuncLit) string {
	w.closures++
	name := w.name + "." + strconv.Itoa(w.closures)
	if w.decl {
		name = w.name + ".func" + strconv.Itoa(w.closures)
	}
	id := w.file + "::" + name
	pos := w.p.fset.Position
	w.p.out.Symbols = append(w.p.out.Symbols, Symbol{ID: id, File: w.file, Name: name, Kind: "closure",
		Start: pos(lit.Pos()).Line, End: pos(lit.End()).Line, Parent: w.id})
	w.p.kind[id] = "closure"
	c := &walker{p: w.p, file: w.file, f: w.f, id: id, name: name}
	c.walk(lit.Type)
	c.walk(lit.Body)
	return id
}

// route recognises mux.HandleFunc("POST /reserve", handler) and mux.Handle(...).
func (w *walker) route(call *ast.CallExpr) bool {
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok || (sel.Sel.Name != "HandleFunc" && sel.Sel.Name != "Handle") || len(call.Args) != 2 {
		return false
	}
	lit, ok := call.Args[0].(*ast.BasicLit)
	if !ok || lit.Kind != token.STRING {
		return false
	}
	pattern, err := strconv.Unquote(lit.Value)
	if err != nil {
		return false
	}
	method, path := "ANY", pattern
	if i := strings.IndexByte(pattern, ' '); i > 0 {
		method, path = pattern[:i], strings.TrimSpace(pattern[i+1:])
	}
	if !strings.HasPrefix(path, "/") {
		return false
	}
	w.walk(sel.X)
	handler := ""
	switch h := call.Args[1].(type) {
	case *ast.FuncLit:
		handler = w.closure(h)
	case *ast.Ident:
		handler = w.resolve(h)
		w.ref(handler, "uses")
	default:
		w.walk(h)
	}
	if handler != "" {
		w.p.out.Routes = append(w.p.out.Routes, Route{Handler: handler, Method: method, Path: path})
	}
	return true
}

func (w *walker) walk(n ast.Node) {
	ast.Inspect(n, func(n ast.Node) bool {
		switch x := n.(type) {
		case *ast.FuncLit:
			w.closure(x)
			return false
		case *ast.CallExpr:
			if w.route(x) {
				return false
			}
			switch fn := x.Fun.(type) {
			case *ast.Ident:
				if dst := w.resolve(fn); dst != "" {
					kind := "uses" // a conversion to a package type
					if k := w.p.kind[dst]; k == "function" {
						kind = "calls"
					}
					w.ref(dst, kind)
				}
			case *ast.SelectorExpr:
				if ids := w.p.methods[fn.Sel.Name]; len(ids) == 1 && w.mayBeLocalType(fn.X) {
					w.ref(ids[0], "calls")
				}
				w.walk(fn.X)
			default:
				w.walk(x.Fun)
			}
			for _, a := range x.Args {
				w.walk(a)
			}
			return false
		case *ast.SelectorExpr:
			w.walk(x.X) // x.Sel is a field or method name, not a package-level identifier
			return false
		case *ast.KeyValueExpr:
			if _, isField := x.Key.(*ast.Ident); !isField {
				w.walk(x.Key)
			}
			w.walk(x.Value)
			return false
		case *ast.Field:
			if x.Type != nil {
				w.walk(x.Type) // skip the field/parameter names
			}
			return false
		case *ast.Ident:
			w.ref(w.resolve(x), "uses")
		}
		return true
	})
}
