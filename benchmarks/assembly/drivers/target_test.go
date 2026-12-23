// Run inside the pinned executor package with a synthetic X11 peer. No desktop required.
package executor

import (
	"encoding/binary"
	"io"
	"net"
	"testing"
	"time"
)

func TestTrialWindowFence(t *testing.T) {
	for _, tc := range []struct {
		label           string
		pid, xid, child uint32
		ok              bool
	}{
		{"target", 89, 42, 42, true}, {"wrongpid", 90, 42, 42, false}, {"wrongxid", 89, 43, 42, false}, {"covered", 89, 42, 43, false},
	} {
		t.Run(tc.label, func(t *testing.T) {
			client, server := net.Pipe()
			defer server.Close()
			defer client.Close()
			server.SetDeadline(time.Now().Add(time.Second * 4))
			backend := &x11TestBackend{conn: client, xtestMajor: 132}
			done := make(chan error, 1)
			go func() {
				done <- withTrialTarget(backend, 89, 42, &trialPoint{X: 101, Y: 75}, func() error {
					if err := backend.mouseButton("left", true); err != nil {
						return err
					}
					return backend.mouseButton("left", false)
				})
			}()
			grabs, releases, downs, ups := 0, 0, 0, 0
			for releases == 0 {
				req := make([]byte, 4)
				if _, err := io.ReadFull(server, req); err != nil {
					t.Fatal(err)
				}
				size := int(binary.LittleEndian.Uint16(req[2:])) * 4
				buf := make([]byte, size)
				copy(buf, req)
				if _, err := io.ReadFull(server, buf[4:]); err != nil {
					t.Fatal(err)
				}
				r := make([]byte, 32)
				r[0] = 1
				switch req[0] {
				case 36:
					grabs++
					continue
				case 37:
					releases++
					continue
				case 43:
					binary.LittleEndian.PutUint32(r[8:], tc.xid)
				case 16:
					if string(buf[8:19]) != "_NET_WM_PID" || buf[4] != 11 {
						t.Fatal("atom")
					}
					r[8] = 55
				case 20:
					if buf[4] != 42 || buf[8] != 55 || buf[12] != 6 || buf[20] != 1 {
						t.Fatal("property")
					}
					r[1] = 32
					r[4] = 1
					r[8] = 6
					r[16] = 1
					r = binary.LittleEndian.AppendUint32(r, tc.pid)
				case 38:
					r[1] = 1
					binary.LittleEndian.PutUint32(r[12:], tc.child)
					r[16] = 101
					r[18] = 75
				case 132:
					if buf[4] == 4 {
						downs++
					} else if buf[4] == 5 {
						ups++
					}
					continue
				default:
					t.Fatal("unexpected op")
				}
				if _, err := server.Write(r); err != nil {
					t.Fatal(err)
				}
			}
			err := <-done
			if grabs != 1 || releases != 1 || ((err == nil) != tc.ok) || downs != ups || (tc.ok && downs != 1) || (!tc.ok && downs != 0) {
				t.Fatalf("unexpected transaction %d %d %d %d %v", grabs, releases, downs, ups, err)
			}
		})
	}
}
