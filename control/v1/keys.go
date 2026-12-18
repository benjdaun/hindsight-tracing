package control

import (
	"crypto/sha256"
	"strings"
)

func Valid(s *Selection) bool {
	if s == nil || len(s.TraceId) != 16 || len(s.Lateral) > 100 || len(s.Reason) == 0 || len(s.Reason) > 32 || strings.IndexFunc(s.Reason, func(r rune) bool { return r < 33 || r > 126 }) >= 0 {
		return false
	}
	for _, id := range s.Lateral {
		if len(id) != 16 {
			return false
		}
	}
	return true
}

// Key unifies retries while keeping distinct lateral groups independent.
func Key(s *Selection) [32]byte {
	h := sha256.New()
	h.Write(s.TraceId)
	for _, id := range s.Lateral {
		h.Write(id)
	}
	h.Write([]byte(s.Reason))
	return [32]byte(h.Sum(nil))
}
