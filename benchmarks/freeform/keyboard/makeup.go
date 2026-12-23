package executor

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"os"
	"strconv"
	"strings"
	"time"
)

// Use the same X11 connection for the target proof and XTest input. The
// server grab covers one chord only. No other client can change focus in it.
func trialTarget(b *x11TestBackend, pid, xid uint32, keys []string) (err error) {
	if err = b.conn.SetDeadline(time.Now().Add(2 * time.Second)); err != nil {
		return err
	}
	defer b.conn.SetDeadline(time.Time{})
	if _, err = b.conn.Write([]byte{36, 0, 1, 0}); err != nil {
		return err
	} // GrabServer
	defer func() {
		if _, e := b.conn.Write([]byte{37, 0, 1, 0}); err == nil {
			err = e
		} // UngrabServer
	}()
	query := func(req []byte) ([]byte, error) {
		binary.LittleEndian.PutUint16(req[2:], uint16(len(req)/4))
		if _, e := b.conn.Write(req); e != nil {
			return nil, e
		}
		return b.readReplyLocked()
	}
	focus, e := query([]byte{x11OpGetInputFocus, 0, 0, 0})
	if e != nil || binary.LittleEndian.Uint32(focus[8:]) != xid {
		return errors.New("focus changed")
	}
	atom := make([]byte, 20)
	atom[0], atom[1], atom[4] = 16, 1, 11 // InternAtom, only if present
	copy(atom[8:], "_NET_WM_PID")
	reply, e := query(atom)
	if e != nil || binary.LittleEndian.Uint32(reply[8:]) == 0 {
		return errors.New("missing PID atom")
	}
	prop := make([]byte, 24)
	prop[0] = 20 // GetProperty
	binary.LittleEndian.PutUint32(prop[4:], xid)
	copy(prop[8:], reply[8:12])
	prop[12], prop[20] = 6, 1 // CARDINAL, one word
	value, e := query(prop)
	if e != nil || len(value) != 36 || value[1] != 32 || binary.LittleEndian.Uint32(value[8:]) != 6 ||
		binary.LittleEndian.Uint32(value[12:]) != 0 || binary.LittleEndian.Uint32(value[16:]) != 1 ||
		binary.LittleEndian.Uint32(value[32:]) != pid {
		return errors.New("process changed")
	}
	ctx := context.Background()
	for _, key := range keys {
		if err = b.keyPress(ctx, key, true, 0); err != nil {
			return err
		}
		defer func(k string) {
			if e := b.keyPress(ctx, k, false, 0); err == nil {
				err = e
			}
		}(key)
	}
	return nil
}

func RunOfflineTrial() error {
	links, e := os.ReadDir("/sys/class/net")
	if _, err := os.Stat("/run/.containerenv"); err != nil || e != nil || len(links) != 1 || links[0].Name() != "lo" || os.Getenv("DISPLAY") != ":91" {
		return errors.New("offline container required")
	}
	ctx := context.Background()
	b, err := dialX11TestBackend(ctx, ":91")
	if err != nil {
		return err
	}
	defer b.close()
	if len(os.Args) != 3 {
		return errors.New("missing target")
	}
	pid, e1 := strconv.ParseUint(os.Args[1], 10, 32)
	xid, e2 := strconv.ParseUint(os.Args[2], 10, 32)
	if e1 != nil || e2 != nil || pid == 0 || xid < 2 {
		return errors.New("invalid target")
	}
	if err = trialTarget(b, uint32(pid), uint32(xid), nil); err != nil {
		return err
	}
	if _, err = os.Stdout.Write([]byte("bound\n")); err != nil {
		return err
	}
	in := json.NewDecoder(os.Stdin)
	for {
		var keys []string
		if err := in.Decode(&keys); err != nil {
			if err == io.EOF {
				return nil
			}
			return err
		}
		if len(keys) > 64 {
			return errors.New("long sequence")
		}
		for _, k := range keys {
			combo := strings.Split(strings.ToLower(k), "+")
			if err = trialTarget(b, uint32(pid), uint32(xid), combo); err != nil {
				return err
			}
			if err = b.roundtrip(ctx); err != nil {
				return err
			}
			time.Sleep(22 * time.Millisecond)
		}
		if _, err = os.Stdout.Write([]byte("ok\n")); err != nil {
			return err
		}
	}
}
