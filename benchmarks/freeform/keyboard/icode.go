package main
import (
    "context"
    "encoding/json"
    "os"
    "io"
    "time"
    "strings"
    "fmt"
    "github.com/icodehq/icode-dive/sidecar/internal/desktop"
    "github.com/icodehq/icode-dive/sidecar/internal/desktop/linux"
)
func main(){
    links,err:=os.ReadDir("/sys/class/net")
    if _,e:=os.Stat("/run/.containerenv");err!=nil||e!=nil||len(links)!=1||links[0].Name()!="lo"||os.Getenv("DISPLAY")!=":91"{panic("offline guest only")}
    b,err:=linux.New()
    if err!=nil{panic(err)}
    in:=json.NewDecoder(os.Stdin)
    for {
        var keys []string
        if err:=in.Decode(&keys);err!=nil{if err==io.EOF{return};panic(err)}
        if len(keys)>64{panic("unbounded input")}
        for _,chord:=range keys {
            parts:=strings.Split(strings.ToLower(chord),"+")
            result,err:=b.Execute(context.Background(),desktop.Action{WindowID:os.Args[1],Type:"press",Keys:parts})
            if err!=nil||!result.OK{panic(fmt.Sprintf("iCode Dive refused: %v",err))}
            time.Sleep(22*time.Millisecond)
        }
        fmt.Println("ok")
    }
}
