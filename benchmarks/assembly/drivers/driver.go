// Copied into the pinned DiveMakeup executor package for the guest-only test.
package executor

import (
    "context"
    "encoding/json"
    "errors"
    "os"
    "time"
    "io"
    "github.com/web-casa/divemakeup/internal/domain"
)

func RunOfflineTrial() error {
    _, err := os.Stat("/run/.containerenv")
    links, e := os.ReadDir("/sys/class/net")
    if err != nil || e != nil || len(links) != 1 || links[0].Name() != "lo" || os.Getenv("DISPLAY") != ":91" {
        return errors.New("offline guest required")
    }
    ctx := context.Background()
    b, err := dialX11TestBackend(ctx, ":91")
    if err != nil {return err}
    defer b.close()
    input := json.NewDecoder(os.Stdin)
    for {
        var p struct {X, Y int}
        if err := input.Decode(&p); err != nil {
            if err == io.EOF {return nil}
            return err
        }
        if p.X<0 || p.X>=1440 || p.Y<19 || p.Y>=900 {return errors.New("outside trial window")}
        if err := b.moveAbs(ctx, domain.Point{X:float64(p.X), Y:float64(p.Y)}); err != nil {return err}
        if err := b.roundtrip(ctx); err != nil {return err}
        time.Sleep(50*time.Millisecond)
        if err := b.mouseButton("left",true);err!=nil{return err}
        if err := b.mouseButton("left",false);err!=nil{return err}
        if err := b.roundtrip(ctx);err!=nil{return err}
        if err := json.NewEncoder(os.Stdout).Encode(map[string]bool{"ok":true});err!=nil{return err}
    }
}
