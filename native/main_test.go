package main

import (
	"context"
	"net"
	"net-merge/internal/engine"
	"net-merge/internal/nics"
	"testing"
	"time"
)

func TestAccount(t *testing.T) {
	a := new(account)
	r := path{Name: "test", Index: 3, Key: "phone", Epoch: "day/1", Remaining: 10}
	a.update(r)
	calls := 0
	grant := func(m message) (policy, error) {
		calls++
		if calls == 1 {
			return policy{Grant: 10}, nil
		}
		return policy{}, nil
	}
	if a.debit(2, 1, grant) || !a.debit(3, 6, grant) || !a.debit(3, 4, grant) || calls != 1 || a.debit(3, 1, grant) {
		t.Fatal("credit escaped limit")
	}
	a.credit = 5
	r.Epoch = "day/0"
	r.Remaining = 0
	if a.update(r) || a.debit(3, 1, grant) {
		t.Fatal("pause retained credit")
	}
	a.valid = time.Now().Add(-time.Second)
	if a.debit(3, 1, grant) {
		t.Fatal("stale policy")
	}
}

func TestHandoffAndPayload(t *testing.T) {
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	bad := nics.Nic{Name: "lost", IP: net.ParseIP("192.0.2.111"), Weight: 100}
	good := nics.Nic{Name: "live", IP: net.ParseIP("127.0.0.1"), Weight: 1}
	s := engine.NewScheduler([]nics.Nic{bad, good})
	b := engine.NewBalancer(s)
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	conn, err := b.DialPinned(ctx, "127.0.0.1", listener.Addr().(*net.TCPAddr).Port)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	if s.Snapshot()[0].Failed == 0 {
		t.Fatalf("expected an actual failed first attempt: %+v", s.Snapshot())
	}
	peer, err := listener.Accept()
	if err != nil {
		t.Fatal(err)
	}
	defer peer.Close()
	conn.SetDeadline(time.Now().Add(time.Second))
	engine.AllowPayload = func(string, int, int) bool { return false }
	defer func() { engine.AllowPayload = nil }()
	if n, e := conn.Write([]byte("x")); n != 0 || e == nil {
		t.Fatal("TCP upload")
	}
	peer.Write([]byte("x"))
	if n, e := conn.Read(make([]byte, 1)); n != 0 || e != net.ErrClosed {
		t.Fatal("TCP download", e)
	}
	s.Update([]nics.Nic{good})
	udp, err := b.ListenUDP(ctx, engine.Fam4, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer udp.Close()
	sender, err := net.ListenPacket("udp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer sender.Close()
	udp.SetDeadline(time.Now().Add(time.Second))
	if n, e := udp.WriteTo([]byte("x"), sender.LocalAddr()); n != 0 || e != net.ErrClosed {
		t.Fatal("UDP upload", e)
	}
	sender.WriteTo([]byte("x"), udp.LocalAddr())
	if n, _, e := udp.ReadFrom(make([]byte, 1)); n != 0 || e != net.ErrClosed {
		t.Fatal("UDP download", e)
	}
}
