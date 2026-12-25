# Step 4: folder names

Folders are named `YYYY-MM_Place_Label`. Events inside a trip are subfolders named by day:
`2025-03_Nepal_Trip/2025-03-14_Kathmandu_Temple`.

## Place

- Offline. A GeoNames snapshot (162,597 populated places with at least 1,000 people,
  CC BY 4.0) ships in `src/photo_sorter/data/places.tsv.gz` (2.7 MB). Lookup uses a
  scikit-learn BallTree with haversine distance. It takes 1.1 s to load once, then about
  0.1 ms per photo. Nothing is sent over the network.
- For each photo with GPS, the 64 nearest places are considered. The chosen town is the
  one that balances size against distance (`log10(population) - km/5`), within
  `town_radius_km` (15). So a photo at the Eiffel Tower gives "Paris", not
  "Paris 15 Vaugirard".
- A photo with no town within 15 km gets only its region and country, for example
  Annapurna Base Camp gives Gandaki Pradesh, Nepal. More than `region_radius_km` (150)
  from any populated place, for example at sea, it gets no place at all.
- A group's place is the most specific level that most of its photos with GPS share:
  - a town, when at least 60% of them share it
  - else a region or country, when at least 75% share it
  - else both countries, when the photos are in two countries
  - else no place.

  A trip through Kathmandu and Pokhara is named "Nepal". Photos without GPS share their
  group's place.
- **Never invented.** A group with no GPS photo gets no place, and the name drops that
  part (`2025-03_Food`).
- Names are GeoNames ASCII names, so folders are portable ("Bali", not "Bāli"). City
  districts (PPLX) and historical or abandoned places are left out of the snapshot.

## Label

- Zero-shot with SigLIP. The mean raw (unmasked) embedding of a group is compared with
  each label's prompt centroid, with a softmax over labels at the model's logit scale.
- `labels.txt` takes `Label: prompt; prompt`, or a bare `label`, which uses the prompt
  "a photo of label". The default list (Tour, Trek, Academic, College Event, Family
  Function, Short Visit, Food, Nature, Temple) has three prompts per label.
- The label is "Other" unless the best label reaches `label_min_prob` (0.40) and beats
  the runner-up by `label_min_margin` (0.10).
- A trip takes the label of its events when events with that label hold at least 60% of
  its photos. Otherwise it is "Trip". A trip's mean embedding is pulled toward whatever
  was photographed most: the demo Nepal trip came out as "Temple" before this rule.
- Without the visual stage there are no labels: `2025-03_Kathmandu`, or `2025-03_Photos`
  when the place is unknown too.

## Other rules

- Small occasions of one month: `YYYY-MM_Place_Misc`.
- Undated photo clusters: `Undated_Label`, or `Undated_Similar-01` with no label.
- `_Screenshots`, `_Documents`, `_Receipts`, `_Memes` and `_Review` are unchanged.
- Sibling names that clash get `-2`, `-3`, compared case-insensitively.
- Every group records how its name was chosen (`name_reason`). The Groups tab shows it,
  and `photo-sorter evaluate` prints it.

## Demo set (108 Commons photos, real SigLIP)

| Folder | Truth |
| --- | --- |
| `2024-10_Nature/2024-10-20_Nature`, `.../2024-10-21_Tour` | Puri beach trip (no GPS) |
| `2024-12_Kolkata_Tour` | Victoria Memorial |
| `2025-01_Kolkata_Tour` | Howrah Bridge |
| `2025-02_Bali_Other` | Dakshineswar temple |
| `2025-03_Nepal_Trip/2025-03-14_Kathmandu_Temple` | Swayambhunath |
| `2025-03_Nepal_Trip/2025-03-15_Kathmandu_Temple` | Boudhanath |
| `2025-03_Nepal_Trip/2025-03-17_Pokhara_Nature` | Phewa Lake |
| `2025-03_Nepal_Trip/2025-03-19_Gandaki-Pradesh_Trek` | Annapurna Base Camp |
| `Undated_Food` | Food downloads |

Grouping scores are unchanged from step 3, because naming does not move photos.

## Known limits

- The town is the nearest prominent populated place, not the landmark or neighbourhood.
  Dakshineswar is 1.8 km from Bali, a real town of 300,000, so the folder says "Bali",
  not "Kolkata". Landmark names (POIs) would need a much larger dataset.
- Dakshineswar came out "Other": Temple 0.52 against Tour 0.48 is too close to call.
  This is the intended, cautious behaviour. Better prompts in `labels.txt` help.
- Labels are only as good as the prompts. They are tuned on the demo set, not on your
  photos. Step 6 measures them on your hand-labelled sample.
- Timing on 3,000 photos: naming adds 1.1 s once, to load the gazetteer, and 0.3 s per
  regroup.
