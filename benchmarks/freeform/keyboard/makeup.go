package executor

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"strings"
	"time"
)

func trialTarget(b *x11TestBackend, pid, xid uint32, keys []string) error {
	return withTrialTarget(b, pid, xid, nil, func() (err error) {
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
	})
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
	pid, xid, err := trialBinding()
	if err != nil {
		return err
	}
	if err = trialTarget(b, pid, xid, nil); err != nil {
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
			if err = trialTarget(b, pid, xid, combo); err != nil {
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
