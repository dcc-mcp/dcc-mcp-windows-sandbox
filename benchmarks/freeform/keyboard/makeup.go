package executor
import (
    "context"
    "encoding/json"
    "errors"
    "os"
    "io"
    "time"
    "strings"
)

func RunOfflineTrial() error {
    links, e := os.ReadDir("/sys/class/net")
    if _,err:=os.Stat("/run/.containerenv");err!=nil || e!=nil || len(links)!=1 || links[0].Name()!="lo" || os.Getenv("DISPLAY")!=":91" {
        return errors.New("offline container required")
    }
    ctx:=context.Background()
    b,err:=dialX11TestBackend(ctx,":91")
    if err!=nil{return err}
    defer b.close()
    in:=json.NewDecoder(os.Stdin)
    for {
        var keys []string
        if err := in.Decode(&keys); err!=nil {
            if err==io.EOF{return nil}
            return err
        }
        if len(keys)>64{return errors.New("long sequence")}
        for _,k:=range keys{
            combo:=strings.Split(strings.ToLower(k),"+")
            for _,key:=range combo{
                if err=b.keyPress(ctx,key,true,0);err!=nil{return err}
            }
            for i:=len(combo)-1;i>=0;i--{
                if err=b.keyPress(ctx,combo[i],false,0);err!=nil{return err}
            }
            if err=b.roundtrip(ctx);err!=nil{return err}
            time.Sleep(22*time.Millisecond)
        }
        if _,err=os.Stdout.Write([]byte("ok\n"));err!=nil{return err}
    }
}
