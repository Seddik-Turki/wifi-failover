package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"os"
	"sync"
	"time"

	"net-merge/internal/engine"
	"net-merge/internal/nics"
	"net-merge/internal/tun"
)

// Only the app-mode child accepts dial requests. The SYSTEM task never accepts
// commands, paths, executable names, addresses or ports from the dashboard.
type path struct {
	Name, IP, Key, Epoch, Group string
	Index                       int
	Remaining                   int64
}
type policy struct {
	Paths []path
	Grant int64
}
type message struct {
	Session, Nonce string
	Mode           string
	Stats          []engine.SlotStats
	Key, Epoch     string
	Need           int
}

var client = &http.Client{Timeout: 2 * time.Second, Transport: &http.Transport{Proxy: nil},
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}

var secretKey []byte
var session = rand.Text()

func sign(data []byte) string {
	mac := hmac.New(sha256.New, secretKey)
	mac.Write(data)
	return hex.EncodeToString(mac.Sum(nil))
}
func exchange(msg message) (policy, error) {
	var reply policy
	msg.Session = session
	msg.Nonce = rand.Text()
	body, err := json.Marshal(msg)
	if err != nil {
		return reply, err
	}
	req, err := http.NewRequest("POST", "http://127.0.0.1:48178/api/engine", bytes.NewReader(body))
	if err != nil {
		return reply, err
	}
	req.Header.Set("X-Merge-Engine", "1")
	if len(secretKey) > 0 {
		req.Header.Set("X-Signature", sign(body))
	}
	res, err := client.Do(req)
	if err != nil {
		return reply, err
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		return reply, errors.New("controller unavailable")
	}
	data, err := io.ReadAll(io.LimitReader(res.Body, 1<<18))
	if err != nil {
		return reply, err
	}
	if len(secretKey) > 0 && !hmac.Equal([]byte(res.Header.Get("X-Signature")), []byte(sign(append(body, data...)))) {
		return reply, errors.New("invalid controller signature")
	}
	err = json.Unmarshal(data, &reply)
	return reply, err
}

type account struct {
	sync.Mutex
	rule   path
	credit int64
	valid  time.Time
}

var accounts sync.Map

func lookup(name string) *account {
	a, _ := accounts.LoadOrStore(name, &account{})
	return a.(*account)
}
func (a *account) update(r path) bool {
	a.Lock()
	defer a.Unlock()
	if r.Key != a.rule.Key || r.Epoch != a.rule.Epoch || r.Index != a.rule.Index {
		a.credit = 0
	}
	a.rule = r
	a.valid = time.Now().Add(4 * time.Second)
	return r.Key == "" || r.Remaining != 0 || a.credit > 0
}
func (a *account) debit(index, n int, grant func(message) (policy, error)) bool {
	a.Lock()
	defer a.Unlock()
	r := a.rule
	if index != r.Index || time.Now().After(a.valid) {
		return false
	}
	if r.Key == "" {
		return true
	}
	if a.credit < int64(n) {
		p, err := grant(message{Mode: "reserve", Key: r.Key, Epoch: r.Epoch, Need: n - int(a.credit)})
		if err != nil {
			return false
		}
		a.credit += p.Grant
	}
	if a.credit < int64(n) {
		a.credit = 0
		a.rule.Remaining = 0
		return false
	}
	a.credit -= int64(n)
	return true
}

func match(rows []path, available []nics.Nic, system bool) []nics.Nic {
	var out []nics.Nic
	for _, nic := range available {
		for _, r := range rows {
			if nic.Name != r.Name || nic.Index != r.Index || nic.IP.String() != r.IP {
				continue
			}
			if system {
				if !lookup(nic.Name).update(r) {
					continue
				}
			} else if r.Key != "" && r.Remaining == 0 {
				continue
			}
			nic.Phone = r.Key != ""
			out = append(out, nic)
			break
		}
	}
	return out
}

type dialRequest struct{ Token, IP string }

func serve(c net.Conn, b *engine.Balancer, token string) {
	defer c.Close()
	c.SetDeadline(time.Now().Add(12 * time.Second))
	var d dialRequest
	if json.NewDecoder(io.LimitReader(c, 1024)).Decode(&d) != nil || subtle.ConstantTimeCompare([]byte(token), []byte(d.Token)) != 1 {
		return
	}
	ip, e := netip.ParseAddr(d.IP)
	if e != nil || !ip.Is4() || !ip.IsGlobalUnicast() || ip.IsPrivate() {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 9*time.Second)
	defer cancel()
	upstream, e := b.DialPinned(ctx, ip.String(), 443)
	if e != nil {
		return
	}
	defer upstream.Close()
	idx := upstream.(interface{ InterfaceIndex() int }).InterfaceIndex()
	if e = json.NewEncoder(c).Encode([]any{upstream.LocalAddr().(*net.TCPAddr).IP.String(), idx}); e != nil {
		return
	}
	c.SetDeadline(time.Time{})
	// Hide TCPConn.ReadFrom/WriteTo so all traffic passes through slot accounting.
	done := make(chan struct{})
	go func() {
		io.Copy(struct{ io.Writer }{upstream}, struct{ io.Reader }{c})
		upstream.(interface{ CloseWrite() error }).CloseWrite()
		close(done)
	}()
	io.Copy(struct{ io.Writer }{c}, struct{ io.Reader }{upstream})
	c.Close()
	select {
	case <-done:
	case <-time.After(time.Second):
	}
}

func main() {
	if len(os.Args) == 2 && os.Args[1] == "-cleanup" {
		tun.CleanupStale()
		return
	}
	system := len(os.Args) == 2 && os.Args[1] == "-system"
	scheduler := engine.NewScheduler(nil)
	scheduler.Adaptive = true
	scheduler.SetAuto(true)
	bal := engine.NewBalancer(scheduler)
	bal.ConnectTimeout = 2500 * time.Millisecond
	bal.FailCooldown = 15 * time.Second
	device := tun.New(bal)
	if system {
		var err error
		secretKey, err = os.ReadFile("system.key")
		if err != nil || len(secretKey) != 64 {
			os.Exit(1)
		}
		tun.CleanupStale()
		engine.AllowPayload = func(name string, index, n int) bool { return lookup(name).debit(index, n, exchange) }
		defer device.Off()
	} else {
		input := bufio.NewScanner(os.Stdin)
		if !input.Scan() || len(input.Text()) < 32 {
			return
		}
		secret := input.Text()
		go func() {
			for input.Scan() {
			}
			os.Exit(0)
		}()
		listener, err := net.Listen("tcp4", "127.0.0.1:0")
		if err != nil {
			panic(err)
		}
		defer listener.Close()
		fmt.Println(listener.Addr().(*net.TCPAddr).Port)
		go func() {
			for {
				c, err := listener.Accept()
				if err != nil {
					return
				}
				go serve(c, bal, secret)
			}
		}()
	}
	go scheduler.RunProbes(nil)
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	last := time.Now()
	var retry time.Time
	failures := 0
	for {
		if system {
			if _, err := os.Stat("stop.request"); err == nil {
				return
			}
		}
		mode := "app"
		if system {
			mode = "waiting"
			if device.IsOn() {
				mode = "system"
			}
		}
		r, err := exchange(message{Mode: mode, Stats: scheduler.Snapshot()})
		var links []nics.Nic
		if err == nil {
			names := []string{}
			for _, x := range r.Paths {
				names = append(names, x.Name)
			}
			if len(names) > 0 {
				found, e := nics.DiscoverNics(names, nil)
				if e == nil {
					links = match(r.Paths, found, system)
				}
			}
		}
		unavailable := err != nil || len(r.Paths) == 0
		if len(links) == 0 {
			for _, row := range r.Paths {
				if row.Key == "" || row.Remaining != 0 {
					unavailable = true
				}
			}
		}
		if unavailable {
			failures++
		} else {
			failures = 0
		}
		if !unavailable || failures >= 3 {
			groups := make(map[string]string)
			for _, row := range r.Paths {
				if row.Group != "" {
					groups[row.Name] = row.Group
				}
			}
			scheduler.UpdateGrouped(links, groups)
		}
		now := time.Now()
		scheduler.Tick(now.Sub(last))
		last = now
		if system {
			if unavailable {
				if failures >= 3 && device.IsOn() {
					device.Off()
				}
			} else if !device.IsOn() && now.After(retry) {
				if e := device.On(); e != nil {
					fmt.Fprintln(os.Stderr, e)
					retry = now.Add(30 * time.Second)
				}
			}
		}
		<-tick.C
	}
}
