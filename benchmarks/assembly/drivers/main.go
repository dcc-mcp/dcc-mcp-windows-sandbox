package main

import (
    "log"
    "github.com/web-casa/divemakeup/internal/executor"
)
func main() {
    if err:=executor.RunOfflineTrial();err!=nil{log.Fatal(err)}
}
