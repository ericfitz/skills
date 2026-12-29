package main

import "example.com/shop/util"

type Notifier interface{ Notify() }

type Mail struct{}

func (Mail) Notify() {}

func send(n Notifier) {
	n.Notify()
}

func main() {
	send(Mail{})
	util.Log("sent")
}
