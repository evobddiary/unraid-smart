package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
)

const (
	smartCommand = "/usr/sbin/smartctl"
	mdCommand    = "/usr/local/sbin/mdcmd"
	policyFile   = "/boot/config/codex-unraid-smart/smart-policy.json"
	runtimeDir   = "/run/codex-unraid-smart"
	socketFile   = runtimeDir + "/smart.sock"
	dashboardGID = 10001
)

var (
	stablePath = regexp.MustCompile(`^/dev/disk/by-id/(ata|nvme|scsi)-[a-zA-Z0-9._:+-]+$`)
	partition  = regexp.MustCompile(`-part[0-9]+$`)
	wholeDisk  = regexp.MustCompile(`^/dev/(sd[a-z]+|nvme[0-9]+(n[0-9]+)?)$`)
)

type Drive struct {
	Serial string `json:"serial"`
	Path   string `json:"path"`
}

type Policy struct {
	AllowTests bool    `json:"allow_tests"`
	Drives     []Drive `json:"drives"`
}

type runCommand func(context.Context, string, ...string) ([]byte, error)

type Bridge struct {
	policy    Policy
	drives    map[string]string
	run       runCommand
	resolve   func(string) (string, error)
	operation sync.Mutex
	lastStart map[string]time.Time
}

func newBridge(policy Policy, run runCommand, resolve func(string) (string, error)) *Bridge {
	drives := make(map[string]string, len(policy.Drives))
	for _, drive := range policy.Drives {
		drives[drive.Serial] = drive.Path
	}
	return &Bridge{policy: policy, drives: drives, run: run, resolve: resolve, lastStart: make(map[string]time.Time)}
}

func validDrivePath(path string) bool {
	return stablePath.MatchString(path) && !partition.MatchString(path)
}

func loadPolicy(reader io.Reader) (Policy, error) {
	var policy Policy
	decoder := json.NewDecoder(reader)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&policy); err != nil {
		return policy, err
	}
	if err := decoder.Decode(new(any)); err != io.EOF {
		return policy, errors.New("expected exactly one policy object")
	}
	serials, paths := make(map[string]bool), make(map[string]bool)
	for _, drive := range policy.Drives {
		if drive.Serial == "" || len(drive.Serial) > 128 || strings.TrimSpace(drive.Serial) != drive.Serial ||
			strings.ContainsAny(drive.Serial, "\r\n\x00") || !validDrivePath(drive.Path) ||
			serials[drive.Serial] || paths[drive.Path] {
			return policy, errors.New("invalid or duplicate disk in policy")
		}
		serials[drive.Serial], paths[drive.Path] = true, true
	}
	return policy, nil
}

func arrayIdle(output []byte) bool {
	required := map[string]string{"mdState": "STARTED", "mdResync": "0", "mdResyncPos": "0"}
	for _, line := range strings.Split(string(output), "\n") {
		key, value, found := strings.Cut(line, "=")
		if expected, known := required[key]; found && known {
			if expected == "" || value != expected {
				return false
			}
			required[key] = ""
		}
	}
	for _, value := range required {
		if value != "" {
			return false
		}
	}
	return true
}

type reportSummary struct {
	Serial string `json:"serial_number"`
	Device struct {
		Protocol string `json:"protocol"`
	} `json:"device"`
	ATA struct {
		SelfTest struct {
			Status struct {
				Value *uint8 `json:"value"`
			} `json:"status"`
		} `json:"self_test"`
	} `json:"ata_smart_data"`
}

func (b *Bridge) readReport(ctx context.Context, serial string) (string, []byte, reportSummary, error) {
	var report reportSummary
	path := b.drives[serial]
	if !validDrivePath(path) {
		return "", nil, report, errors.New("drive is not allowlisted")
	}
	device, err := b.resolve(path)
	if err != nil || !wholeDisk.MatchString(device) {
		return "", nil, report, errors.New("configured disk is unavailable")
	}
	data, err := b.run(ctx, smartCommand, "-j", "-x", device)
	if err != nil || json.Unmarshal(data, &report) != nil {
		return "", nil, report, errors.New("SMART report unavailable")
	}
	if report.Serial != serial {
		return "", nil, report, errors.New("configured path does not match the disk serial")
	}
	return device, data, report, nil
}

func sendJSON(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(value)
}

func (b *Bridge) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/health", func(w http.ResponseWriter, _ *http.Request) {
		sendJSON(w, http.StatusOK, map[string]any{"drives": len(b.drives), "allow_tests": b.policy.AllowTests})
	})
	mux.HandleFunc("GET /v1/drives", func(w http.ResponseWriter, _ *http.Request) {
		serials := make([]string, 0, len(b.drives))
		for _, drive := range b.policy.Drives {
			serials = append(serials, drive.Serial)
		}
		sendJSON(w, http.StatusOK, serials)
	})
	mux.HandleFunc("GET /v1/report", func(w http.ResponseWriter, r *http.Request) {
		serial := r.URL.Query().Get("serial")
		if _, ok := b.drives[serial]; !ok {
			http.Error(w, "Drive not allowlisted.", http.StatusNotFound)
			return
		}
		if !b.operation.TryLock() {
			http.Error(w, "A SMART command is already in progress.", http.StatusServiceUnavailable)
			return
		}
		defer b.operation.Unlock()
		_, data, _, err := b.readReport(r.Context(), serial)
		if err != nil {
			http.Error(w, err.Error(), http.StatusConflict)
			return
		}
		sendJSON(w, http.StatusOK, json.RawMessage(data))
	})
	mux.HandleFunc("POST /v1/test", b.startTest)
	return mux
}

func (b *Bridge) startTest(w http.ResponseWriter, r *http.Request) {
	if !b.policy.AllowTests {
		http.Error(w, "SMART test starts are disabled by the host.", http.StatusForbidden)
		return
	}
	var request struct {
		Serial string `json:"serial"`
		Kind   string `json:"kind"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 512))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&request) != nil || decoder.Decode(new(any)) != io.EOF ||
		(request.Kind != "short" && request.Kind != "long") {
		http.Error(w, "Invalid SMART test request.", http.StatusBadRequest)
		return
	}
	if _, ok := b.drives[request.Serial]; !ok {
		http.Error(w, "Drive not allowlisted.", http.StatusNotFound)
		return
	}
	if !b.operation.TryLock() {
		http.Error(w, "A SMART command is already in progress.", http.StatusServiceUnavailable)
		return
	}
	defer b.operation.Unlock()
	if time.Since(b.lastStart[request.Serial]) < 24*time.Hour {
		http.Error(w, "A test was attempted on this drive in the last 24 hours.", http.StatusConflict)
		return
	}
	if !b.checkArray(r.Context()) {
		http.Error(w, "Array is busy or its status is unknown.", http.StatusConflict)
		return
	}
	device, _, report, err := b.readReport(r.Context(), request.Serial)
	if err != nil {
		http.Error(w, err.Error(), http.StatusConflict)
		return
	}
	state := report.ATA.SelfTest.Status.Value
	if report.Device.Protocol != "ATA" || state == nil || *state>>4 == 15 {
		http.Error(w, "An ATA self-test cannot safely start on this drive.", http.StatusConflict)
		return
	}
	if !b.checkArray(r.Context()) {
		http.Error(w, "Array is busy or its status is unknown.", http.StatusConflict)
		return
	}
	still, err := b.resolve(b.drives[request.Serial])
	if err != nil || still != device {
		http.Error(w, "Disk changed before test start.", http.StatusConflict)
		return
	}
	b.lastStart[request.Serial] = time.Now()
	data, err := b.run(r.Context(), smartCommand, "-j", "-t", request.Kind, device)
	if err != nil || !json.Valid(data) {
		http.Error(w, "SMART test start could not be confirmed.", http.StatusBadGateway)
		return
	}
	sendJSON(w, http.StatusAccepted, json.RawMessage(data))
}

func (b *Bridge) checkArray(ctx context.Context) bool {
	data, err := b.run(ctx, mdCommand, "status")
	return err == nil && arrayIdle(data)
}

func execute(ctx context.Context, path string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, path, args...)
	cmd.Env = []string{"PATH=/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL=C"}
	out, err := cmd.Output()
	var exit *exec.ExitError
	// Report health and historical warning bits do not make a readable report invalid.
	if path == smartCommand && len(args) > 1 && args[1] == "-x" &&
		errors.As(err, &exit) && exit.ExitCode() > 0 && exit.ExitCode()&7 == 0 {
		err = nil
	}
	return out, err
}

func main() {
	f, err := os.Open(policyFile)
	if err != nil {
		log.Fatal(err)
	}
	policy, err := loadPolicy(f)
	f.Close()
	if err != nil {
		log.Fatal(err)
	}
	if err = os.Mkdir(runtimeDir, 0755); err != nil && !os.IsExist(err) {
		log.Fatal(err)
	}
	dir, err := os.Lstat(runtimeDir)
	if err != nil || !dir.IsDir() || dir.Mode().Perm()&0022 != 0 {
		log.Fatal("Unsafe runtime directory.")
	}
	// The boot launcher owns the runtime directory and clears a stale socket only
	// after it has acquired the singleton lock.
	listener, err := net.Listen("unix", socketFile)
	if err != nil {
		log.Fatal(err)
	}
	defer listener.Close()
	if err = os.Chown(socketFile, 0, dashboardGID); err != nil {
		log.Fatal(err)
	}
	if err = os.Chmod(socketFile, 0660); err != nil {
		log.Fatal(err)
	}
	bridge := newBridge(policy, execute, filepath.EvalSymlinks)
	server := http.Server{Handler: bridge.routes(), ReadHeaderTimeout: 2 * time.Second,
		ReadTimeout: 4 * time.Second, WriteTimeout: 80 * time.Second, IdleTimeout: 10 * time.Second,
		MaxHeaderBytes: 4096}
	fmt.Println("SMART bridge is listening on its local Unix socket.")
	log.Print(server.Serve(listener))
}
