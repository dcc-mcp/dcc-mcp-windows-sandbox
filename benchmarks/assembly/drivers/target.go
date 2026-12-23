// Shared by the two guest-only adapters built against the pinned executor.
package executor

import (
	"encoding/binary"
	"errors"
	"os"
	"strconv"
	"time"
)

type trialPoint struct{ X, Y int }

func trialBinding() (uint32, uint32, error) {
	if len(os.Args) != 3 {
		return 0, 0, errors.New("missing target")
	}
	pid, e1 := strconv.ParseUint(os.Args[1], 10, 32)
	xid, e2 := strconv.ParseUint(os.Args[2], 10, 32)
	if e1 != nil || e2 != nil || pid == 0 || xid < 2 {
		return 0, 0, errors.New("invalid target")
	}
	return uint32(pid), uint32(xid), nil
}

// Use the same X11 connection for the target proof and XTest input. The
// server grab covers one operation. No other client can change focus in it.
func withTrialTarget(b *x11TestBackend, pid, xid uint32, point *trialPoint, send func() error) (err error) {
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
	if point != nil {
		req := make([]byte, 8)
		req[0] = 38 // QueryPointer on root, whose top child must be the Blender client under dwm.
		binary.LittleEndian.PutUint32(req[4:], b.root)
		pos, e := query(req)
		if e != nil || pos[1] != 1 || binary.LittleEndian.Uint32(pos[12:]) != xid ||
			int(int16(binary.LittleEndian.Uint16(pos[16:]))) != point.X ||
			int(int16(binary.LittleEndian.Uint16(pos[18:]))) != point.Y {
			return errors.New("pointer target changed")
		}
	}
	return send()
}
