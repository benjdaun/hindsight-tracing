# Iteration 2 · memory geometry

Using the original recorder and 0% head sampling, hold each payload pool
at 128 MiB and change its slot width. Each sustained trial runs long enough
to reach actual eviction on all three agents. Compare the final eviction
age at the busiest agent. Raw costs below predate the packed format.

| Slot KiB | Slots | Min age at eviction (s) | Warm 32-byte write (µs) |
| ---: | ---: | ---: | ---: |
| 32 | 4,096 | 1.28 | 1.65 |
| 16 | 8,192 | 2.54 | 1.66 |
| 8 | 16,384 | 5.13 | 1.67 |
| 4 | 32,768 | 10.52 | 1.44 |
| 2 | 65,536 | 20.86 | 1.54 |
| 1 | 131,072 | 42.69 | 1.62 |

Choose 2 KiB. It leaves headroom for bursts and larger error payloads,
and uses half as much ring metadata as 1 KiB. The pool needs 136.25 MiB
plus the 4 KiB header. No untriggered exports or dropped records occurred.
The single-write API still needs optimization. The next iteration packs
raw events and caches resource metadata for standard OTel spans.
