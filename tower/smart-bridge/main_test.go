package main

import (
	"context"
	"errors"
	"net/http/httptest"
	"strings"
	"testing"
)

const idle = "mdState=STARTED\nmdResync=0\nmdResyncPos=0\n"
const ataReport = `{"serial_number":"TEST-1","device":{"protocol":"ATA"},"ata_smart_data":{"self_test":{"status":{"value":0}}}}`

func TestArrayStateFailsClosed(t *testing.T) {
	for _, status := range []string{
		"mdState=STARTED\nmdResync=0\n",
		strings.Replace(idle, "mdResync=0", "mdResync=2380", 1),
		strings.Replace(idle, "mdResyncPos=0", "mdResyncPos=2380", 1),
		strings.Replace(idle, "STARTED", "STOPPED", 1),
		idle + "mdResync=999\n",
	} {
		if arrayIdle([]byte(status)) {
			t.Errorf("accepted unavailable or busy state: %q", status)
		}
	}
	if !arrayIdle([]byte(idle + "mdResyncAction=check P\n")) {
		t.Fatal("idle array was rejected")
	}
}

func TestBridgeReadAndTestPolicy(t *testing.T) {
	for _, tc := range []struct {
		name, method, uri, payload, report, array string
		allow                                     bool
		wantHTTP, wantStarts                      int
	}{
		{"read allowed disk", "GET", "/v1/report?serial=TEST-1", "", ataReport, idle, false, 200, 0},
		{"read unknown disk", "GET", "/v1/report?serial=/dev/sda", "", ataReport, idle, false, 404, 0},
		{"reject extra argument", "POST", "/v1/test", `{"serial":"TEST-1","kind":"short","arg":"-X"}`, ataReport, idle, true, 400, 0},
		{"read only", "POST", "/v1/test", `{"serial":"TEST-1","kind":"short"}`, ataReport, idle, false, 403, 0},
		{"wrong physical disk", "POST", "/v1/test", `{"serial":"TEST-1","kind":"short"}`, strings.Replace(ataReport, "TEST-1", "OTHER", 1), idle, true, 409, 0},
		{"parity check", "POST", "/v1/test", `{"serial":"TEST-1","kind":"short"}`, ataReport, strings.Replace(idle, "mdResync=0", "mdResync=1000", 1), true, 409, 0},
		{"running SMART", "POST", "/v1/test", `{"serial":"TEST-1","kind":"long"}`, strings.Replace(ataReport, `"value":0`, `"value":249`, 1), idle, true, 409, 0},
		{"bounded ATA test", "POST", "/v1/test", `{"serial":"TEST-1","kind":"short"}`, ataReport, idle, true, 202, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			starts := 0
			runner := func(_ context.Context, path string, args ...string) ([]byte, error) {
				if path == mdCommand && strings.Join(args, " ") == "status" {
					return []byte(tc.array), nil
				}
				if path != smartCommand {
					return nil, errors.New("unexpected command")
				}
				switch strings.Join(args, " ") {
				case "-j -x /dev/sdb":
					return []byte(tc.report), nil
				case "-j -t short /dev/sdb":
					starts++
					return []byte(`{}`), nil
				default:
					t.Errorf("unexpected smartctl arguments: %q", args)
					return nil, errors.New("unexpected arguments")
				}
			}
			service := newBridge(Policy{AllowTests: tc.allow, Drives: []Drive{
				{Serial: "TEST-1", Path: "/dev/disk/by-id/ata-test"},
			}}, runner, func(string) (string, error) { return "/dev/sdb", nil })
			response := httptest.NewRecorder()
			service.routes().ServeHTTP(response, httptest.NewRequest(tc.method, tc.uri, strings.NewReader(tc.payload)))
			if response.Code != tc.wantHTTP || starts != tc.wantStarts {
				t.Fatalf("status=%d starts=%d; expected status=%d starts=%d", response.Code, starts, tc.wantHTTP, tc.wantStarts)
			}
		})
	}
}

func TestConfigAllowsOnlyWholeDiskIdentifiers(t *testing.T) {
	for _, path := range []string{"/dev/sda", "/dev/disk/by-id/ata-test-part1", "/dev/disk/by-id/ata-/../../sda"} {
		if validDrivePath(path) {
			t.Errorf("accepted invalid drive path %q", path)
		}
	}
	if !validDrivePath("/dev/disk/by-id/ata-WDC_WD20EFPX_TEST") {
		t.Fatal("rejected stable ATA disk path")
	}
}
