# Compose resource snapshots

Docker stats samples taken during one disabled trial and one traced trial
of iteration 3. Percentages use 100% for one CPU core. These are snapshots,
not maxima. tmpfs memory accounting depends on which process touched a page
first. Each pair shares one 136.25 MiB mapping plus the header.

| Process | Disabled CPU | Traced CPU | Disabled MiB | Traced MiB |
| --- | ---: | ---: | ---: | ---: |
| Gateway | 24.11% | 33.05% | 45.77 | 92.46 |
| Orders | 25.75% | 34.15% | 44.79 | 96.16 |
| Inventory | 16.18% | 22.61% | 44.80 | 126.90 |
| Gateway agent | — | 2.78% | — | 33.82 |
| Orders agent | — | 3.46% | — | 35.94 |
| Inventory agent | — | 3.97% | — | 35.74 |
| Coordinator | — | 0.92% | — | 9.86 |
