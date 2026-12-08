# Hydrogeology explorer - user guide

Installation, configuration (`config.toml`) and starting the server are described in the
[README](../README.md). This guide describes how to use the explorer and how each data source
is read and interpreted.

The server binds only to localhost (<http://127.0.0.1:8765> by default; set `[server] port` in
`config.toml` or pass `--port`). Stop it by closing its window or pressing Ctrl+C in it.

## Use

1. Click the map to add two or more vertices, from A to B. Undo or clear to redraw.
   Clicks keep adding vertices (up to 500) until you **double-click** to finish
   the line; the section already loads and updates while you draw. A finished
   line is kept: map clicks no longer change it, so a stray click cannot discard
   the line or its section. Press **Clear line** to draw a new one (or **Undo
   last point** to reopen and edit it). While a line is still being drawn,
   drag any of its points (the cursor shows a hand) to move it.
   Whether data has loaded does not matter: a fast (cached) load between two
   clicks no longer resets a line that is still being drawn. The line info
   below the map says whether the line is still being drawn or finished.
   The example button draws a finished line around the current map centre,
   initially RD 92841, 475148.
   Two panels float on the map: **Map layers** (basemap and data layers) and
   the **Legend**, which lists only the data layers that are ticked. Drag a
   panel by its title bar to move it, and use its arrow button to fold it
   away; position and folded state are remembered in your browser (on a
   narrow screen they start folded). In **Map layers**, the background maps
   (AHN elevation, LHM model, paleogeography) come first; below a line follow the
   measurement layers (boreholes, heads, salinity). The basemaps are
   **OpenStreetMap**, **Aerial photo (PDOK, current)** (the national
   high-resolution orthophoto, `Actueel_orthoHR`) and **Satellite (Esri World
   Imagery)**; `[map] basemaps` in `config.toml` chooses which are offered and
   in which order (for example `basemaps = ["osm", "aerial"]`), the first being
   shown at start. The **Profile location** map beside the section uses the
   same basemap.
   The cross-section has the same kind of panels: **Section layers** ticks what
   is drawn over the model cells in the current view (borelogs, groundwater
   screens and heads, salinity measurements, LHM flow lines, the Holocene cover
   resistance strip, REGIS aquitard shading, AHN ground level), and its
   **Legend** lists, per layer, what is drawn. Both are movable and foldable,
   and the ticks are remembered in your browser.
   A circle in the margin left of the page title shows the server's state; once the title
   is scrolled out of view, a thin line along the top of the window takes
   over. Green: live and idle. Yellow: working (also during start-up), or
   slow to answer. Red: not responding - the connection is refused twice in
   a row, or nothing has come back from the server for 45 s. Hover the circle
   or line to see what the server is working on now (with how long each has
   been running, including paleogeography map tiles being drawn) and what is
   lined up next (with how long each has been waiting).
   When it is red, a message at the top says the server has stopped
   or crashed: restart it with `pixi run start` and reload the page.
   The manual **Reload/Load/Refresh cache** buttons are folded into a collapsed
   **Manual loading and caches** section under the analysis controls, since
   everything loads automatically; open it to force a reload, clear a disk
   cache or load the DINOloket reference (which is never fetched automatically).
2. Select the elevation window in **metres NAP, positive upward**, not depth
   below ground. Defaults are +20 to -150 m NAP.
3. BRO borehole locations and groundwater well locations are searched for the
   visible map extent in the background and refresh when you pan or zoom,
   ready to display instantly. This location-only search includes records
   under review; it does not download lithology. The map opens with
   **BRO borehole locations**, **Groundwater heads (2000-present)** and
   **Salinity measurement locations** all unchecked in the layer control;
   tick a box to show that layer's already-loaded markers.
4. Drawing a line already loads everything automatically (see Automatic
   background loading). **Show hydrogeology along line** starts the three
   models - geology, local salinity and the LHM model - immediately; near-line
   head measurements from 2000 onward and then borelogs follow in the
   background once the models are in. Online sources may take a few minutes; status
   messages show whether a job is queued or running. Right after the server
   has started, the first requests wait for the scientific libraries to load
   (roughly 30-60 s, longer on a cold disk); the status messages then say
   "server still starting up". Later requests are fast, so keep the server
   window open between sessions rather than restarting it.
5. Inspect the interpretation and **Hydrogeological cross-section**. It uses one
   distance/elevation axis, drawing REGIS first (background), GeoTOP next, and
   available observed borehole columns last (foreground). Switch between
   lithology, stratigraphy and **Groundwater salinity (chloride)**; hover for
   source, unit and elevation details. REGIS layer tooltips also show the
   calculated transmissivity (aquifers) or resistance (aquitards) at that
   position, clipped to the selected elevation window; a missing kh/kv value
   at that position is reported as not calculated rather than guessed or
   substituted from the layer average. GeoTOP voxel tooltips likewise show, on
   a new line, the underlying REGIS layer(s) overlapping that voxel's own
   elevation and their transmissivity/resistance there (not necessarily the
   same boundaries as the voxel, since the two models sample independently).
   Only REGIS units with an actually calculable transmissivity or resistance
   are cross-referenced this way; unclassified complex units without a
   calculable value (e.g. "mv", "hlc") are excluded from the GeoTOP tooltip,
   though they are still shown normally in the main REGIS layer tooltip. A
   voxel with no calculable REGIS unit states this explicitly.
   Salinity mode replaces the geology/head
   overlays, rather than adding a second cross-section.
   Use **Zoom in**, **Zoom out**, or the mouse wheel to zoom around the pointer,
   and drag with either the left or right mouse button to pan; release to
   update the view. The browser context menu is suppressed over the section
   so right-button dragging is uninterrupted. **Reset section view** restores the full extent.
   Distance/elevation ticks update with the zoom; source cells are clipped to
   the visible plot, without resampling data or changing the interpretation.
   Every section mode (lithology, stratigraphy, salinity, LHM) draws on exactly
   the same frame and distance/elevation axes, and the page layout keeps the
   chart in the same place and at the same size when switching modes (the
   salinity and LHM option rows share one fixed-height slot; the scrollbar
   width is always reserved; all explanatory text sits below the chart, and the
   only line directly above it is the one-line position readout), so a position
   (x, z) lines up precisely between modes. Cell edges still differ where the models differ in resolution.
   The **Hydrogeological cross-section** card is always shown: before any
   section data has arrived it holds an empty frame of the same size, saying
   "Draw a line on the map..." or "Loading the cross-section...", so the page
   does not jump when geology loads.
   In the lithology/stratigraphy view, REGIS and GeoTOP cells are painted as
   one image (a canvas) rather than tens of thousands of SVG elements, and
   their tooltip is built only for the cell under the pointer (same text as
   before), so zooming and panning redraw quickly; rapid mouse-wheel steps are
   combined into one redraw per frame. Boreholes, heads and the cover
   resistance strip remain separate elements with their own tooltips.
   Moving over the plot shows a crosshair and a linked red location on both the
   main map and the miniature **Profile location** map beside the section;
   the high-contrast crosshair remains at the last inspected position when
   leaving the plot, so the map can be inspected. Hovering the Holocene cover
   resistance strip above the plot moves the vertical guide line and both map
   locations the same way (the cursor then shows only the distance).
   Resetting/changing the section clears it.
   Section zoom and the **Profile location** map follow each other: zooming or
   panning the section fits the profile map to the part of the line shown, and
   zooming (mouse wheel or +/-) or panning the profile map sets the section to
   the part of the line inside the map, keeping its elevation window. Zooming
   the map out over the whole line shows the whole line again. It represents the line position
   (not a borehole's off-line location). Map positions use a 25 m RD chainage
   trace, including every bend, transformed to WGS84 and interpolated between
   trace points. Drawing a new line or changing elevations resets the zoom.
   In lithology mode, GeoTOP cell tooltips include both the lithology and the
   stratigraphic code/unit name. Missing stratigraphy is explicitly unavailable;
   unknown codes are retained as untranslated rather than guessed.
6. Expand source/limitations panels. Download the complete JSON result to retain
   coordinates, timestamps, model versions, variable names, original codes,
   geometry, hydraulic units, summaries and warnings.
   The geology discussion includes **Depositional age and environment** for
   units intersecting the loaded line/elevation window (not the zoomed viewport).
   This is an offline, paraphrased regional synthesis of the supplied
   Weerts et al. (2000), *De lithostratigrafische indeling van Nederland -
   Formaties uit het Tertiair en Kwartair*, TNO NITG 00-95-A: formation descriptions,
   Appendix B (Kreftenheye), Appendix C (environments), Appendix D (relative
   succession), and the explicitly historical Table A.7 (age correlations).
   Each entry cites its source location, including PDF page numbers where used.
   Ages are broad formation/stage context, not measured dates of model cells.
   Rounded numerical ranges translate conventional time-scale context; they
   are not numerical bounds reported by the source. `ky BP` means thousand
   years before 1950; `Ma BP` means million years before 1950.
   Coastal dunes and beaches are distinguished from the broader marine/coastal
   Naaldwijk formation where a Schoorl or Zandvoort member code is available.
   The 2000 report predates some current nomenclature: Boxtel, Woudenberg,
   unresolved composite and unknown units explicitly remain unassigned rather
   than being silently equated to historical formations. Marine deposition
   does not establish present-day groundwater salinity.
   Context is assembled after loading model results, so existing persistent
   section caches also gain it on a new analysis without model reads or cache
   refresh. It is included as `deposition` in the section JSON. The PDF is not
   served, copied into the repository or read on each request; no additional
   online lookup or dependency is required.
7. Set the **Observation distance from line** (25-500 m, default 250 m). Purple
   (BHR-G), orange (BHR-GT) and green (BHR-P) markers show all locations in
   the visible map extent. Click a marker within the selected-line buffer to
   request its lithology; locations outside the buffer remain mapped but
   cannot trigger a log request. Under-review locations have an amber outline
   and caution.
   The combined section shows loaded boreholes; click a column or use the
   selector for the full depth log and original lithological interval table.
   **Reload boreholes** refreshes the current extent, and
   **Zoom to boreholes** fits those visible locations and the line. The map
   layer control toggles borehole locations and starts unchecked.
   **Download borelogs (JSON)** saves
   only the locations and lithology logs that have been loaded. Button
   descriptions are available as mouseover tooltips to keep the sidebar compact.
8. Blue map markers show groundwater wells whose filters have BRO dossier
   coverage or DINOloket archive data overlapping 2000-present; cyan markers
   are wells that exist only in the DINO archive (not in BRO). Enable
   **Groundwater heads (2000-present)**
   in the map layer control to show them (unchecked by default). A well popup
   lists each filter separately.
   The map search reads only metadata (BRO dossier periods, DINO filter
   periods), never head series for distant filters.
   **Load heads** retrieves recent measurements independently
   of the models, using the same observation buffer. It searches the entire
   line corridor even if part of the line is outside the visible map.
9. In the section, a blue bar shows the physical screen interval; a coloured
   point at the screen midpoint is labelled with the median head. An open
   diamond marks the median head elevation, connected to the screen by a
   dashed line. Screen elevation and head elevation are different quantities.
   Zoom the section to inspect shallow filters. Missing screen elevations
   prevent plotting but do not discard an otherwise valid head median.
10. Inspect **Groundwater flow patterns -- measured heads**, its station/filter
    table, quality counts, actual time coverage and screen-aware comparisons.
    **Download heads (JSON)** exports metadata, individual recent measurements
    with qualifiers, inclusion flags, medians, warnings and flow comparisons.
    The section itself only receives each filter's median and metadata (a few
    tens of kB); the individual measurements - often tens of MB for a line,
    with logger series of up to ~150,000 values per filter - are requested
    from the server only when you click the download button, which can take
    several seconds.
11. Select **Groundwater salinity (chloride)** in the section's **Colour by**
    dropdown. **Salinity view** defaults to **p50 + p25/p50/p75 uncertainty
    overlay**; individual p25, p50 and p75 colour views are also available.
    In combined view, choose the **Uncertainty threshold**: 1 g/L
    (brackish/saline), 5 g/L, or 0.15 g/L (fresh/brackish). Circles are
    groundwater analyses; diamonds are geophysical chloride estimates, using
    the same colour bins. Valid source screen intervals appear as vertical
    bars. Hover for p25/p50/p75 model values or observation typecode, chloride,
    dates and off-line distance; a single geophysical measurement (no
    explicit count) shows its one date and n=1, rather than a bogus date
    range or an unknown count. The shared zoom, pan and linked map cursor
    continue to work and are retained when changing colour mode.
    Percentile/threshold changes reuse loaded data without new source requests.
    REGIS aquitard and complex/unclassified layers, from the loaded geology
    section, are shaded as a light overlay on top of the chloride values
    (without blocking their tooltips), with a corresponding legend entry;
    aquifers are not shaded.
12. **Load salinity** works independently of geology and
    head retrieval. Selecting salinity mode also loads it if necessary.
    **Groundwater salinity -- NHI fresh-salt** summarizes the visible elevation
    window's full transect (not the current zoom), shows source warnings and
    offers a table and **Download salinity (JSON)**. Salinity observations use
    the same 25-500 m observation buffer; they are not restricted to 2000-present.
13. In the overview map's layer control, enable **Salinity measurement
    locations** to browse the full visible extent without drawing a line.
    Pink sites contain groundwater analyses (ANA), brown sites geophysical
    estimates, and purple sites both methods. These three symbols appear in the
    map's Legend panel while the layer is ticked. Depth/method records sharing
    the same site name and RD coordinates are grouped into one marker.
    Popups show source typecodes, record counts and available elevation range.
    They intentionally do not claim a current salinity value.
    Panning/zooming refreshes locations in the background independently of BRO
    inventories or transect analyses; disabling the layer stops new lookups.
    **Reload visible salinity locations** in the source-details panel retries
    the current viewport. This layer is off by default and loads only local
    GeoPackage metadata, never the chloride NetCDF or concentration fields.
    Source dates, depths and off-line locations are not filtered by the
    cross-section settings.
14. Select **LHM fresh-salt model** in the section's **Colour by**
    dropdown, or use **Load LHM model**; it also loads automatically in the
    background once geology and salinity are ready (see Automatic background
    loading below), so it is often already available when you switch to it.
    It samples the LHM4.1-ZZ V35kpslr transient
    fresh-salt model run (head, freshwater-equivalent head, chloride and face
    fluxes, all iMOD IDF rasters) along the drawn line, using `imod-python`
    for every IDF read and the along-line sampling (`imod.idf.open`,
    `imod.select.cross_section_linestring`). Choose the **LHM year** (default
    2020; only timesteps from 2020 onwards are used - earlier years in the
    run are ignored - and they are listed once the first section has
    loaded); if the exact requested year is unavailable, the nearest
    available one is used automatically and reported in a warning. Each year
    is shown with the sea-level rise it represents, hardcoded as supplied:
    2020 0 m, 2078 +0.5 m, 2129 +1 m, 2205 +2 m, 2277 +3 m (a year outside
    this list shows "sea level unknown"). The year and sea level appear in
    the year selector, the LHM status line and in the top-left corner of the
    section. Changing the year re-samples the line for that year
    specifically, independent of the line/elevation window; a year already
    loaded for the current line is reused instantly. **Play years as movie**
    steps through all years (2020-2277) in a loop, with a selectable **Frame
    time** (0.8, 1.5 or 3 s per year); it first loads any year not yet
    loaded for this line (about 1 s each, then cached), and the shared zoom
    stays as it is. While the movie plays, heads are coloured on one scale
    across all years (chloride classes are fixed anyway), so colour changes
    reflect real changes between years. Press **Stop movie**, pick a year,
    or switch the colour-by view away from LHM to stop it. Choose **LHM colour by**
    (chloride, freshwater head or head); hover a cell for all three values and
    its layer's top/bottom. Thin grey **streamlines** show flow direction from
    a stream-function contouring of the projected horizontal flux (Olsthoorn's
    method, the same approach as `imod.visualize.streamfunction`); they are a
    qualitative flow-direction visualisation, not particle travel time, and do
    not represent flow perpendicular to the line. Toggle them off with
    **LHM flow lines** in the section's **Section layers** panel. Where BRO heads are also loaded, every loaded
    screen is drawn as a blue bar, exactly as in the lithology/stratigraphy
    section - including wells with several screens at different depths.
    Each screen with a median head gets the same glyph as in the lithology
    section: a circle at the screen midpoint and a dashed line to a diamond at
    the BRO median head. Here the circle's fill is the difference between the
    nearest LHM layer's head at that position and the BRO median (labelled
    Δ), on a diverging scale (red = LHM higher than observed, blue = LHM
    lower, white ~ no difference), scaled to the largest difference in the
    current section, with a separate legend row; the comparison table lists
    the exact difference per well/filter. A grey circle (labelled with the
    median h) means no LHM layer/head value exists at that screen's depth or
    position, not a missing screen. REGIS aquitard and complex/unclassified
    layers, from the loaded geology section, are shaded as a light overlay on
    top of the LHM values (without blocking their tooltips), with a
    corresponding legend entry; aquifers are not shaded.
    Layer top/bottom values
    at or above 90 m NAP are the model's own placeholder for an
    inactive/pinched-out layer at that position and are excluded, not
    interpreted as real elevations. **Download LHM section (JSON)** exports
    the sampled layers, streamlines and warnings.

Lines must be at least 100 m long, with 2 to 500 vertices; there is no maximum
length or bounding-box cap, so long or widely bent regional transects are
selectable. Sampling is equally spaced at approximately 100 m, including
endpoints, so very long lines produce proportionally more sample points and
larger model reads/requests. Borehole and groundwater-head location searches
across the *visible map extent* (not the line) have their own independent
size limit unrelated to the line; if the extent needs more tiles than that
limit allows, the selected line's own search corridor is prioritised instead
of failing outright (see Responsive map and background requests below), but
the rest of the visible extent may still show sparse or no data for a very
large or widely bent selection. The cross-section sampling along the line
itself is unaffected by that limit either way.
Changing the line or elevation
window clears loaded lithology logs; the map locations remain visible, and the
line corridor is recalculated. Changing the buffer recalculates which locations
can load lithology and clears outdated head series. Changing the line also
clears head series and the flow summary; changing only the elevation window
retains heads and adjusts their plot clipping.
Changing the line, observation buffer or elevation window invalidates salinity
data; reload it to sample the new selection. Changing the line or elevation
window also invalidates the loaded LHM section.

## Responsive map and background requests

The map is initialized from coordinates embedded in the page, without waiting
for an API/configuration request or any geological or groundwater lookup.
Leaflet assets and basemap tiles still require internet.

After map initialization, borehole and groundwater metadata searches run
independently in the background. You can draw, pan, zoom and request a section
while location inventories are loading. Results are applied only to the
selection that requested them; repeated map movements coalesce into the latest
pending extent. Head-location metadata is reused when only the line changes.
Successful well-location and complete availability metadata are cached on disk,
as are downloaded head series, **until manually refreshed**. Panning across
overlapping areas and restarting the server reuse them without contacting BRO.
Visible-map-extent searches for BRO borehole/well locations split the extent
into 5 km tiles (per object type) and search them with bounded concurrency
(4 at a time) rather than one at a time, so panning to a newly uncached area
still returns promptly instead of appearing stuck; concurrency is kept modest
to avoid triggering BRO rate limiting. Already-cached tiles are served
instantly regardless. If the visible extent needs more tiles than the BRO
search limit (64) allows, a selected line's own search corridor takes
precedence: those tiles are searched first and the rest of the visible
extent is simply left unsearched instead of the whole request failing, so a
drawn line keeps returning its nearby borehole/head locations even when the
map is zoomed out too far to search in full; this is reported as a warning
(`tiles_truncated` in the JSON), not an error. The corridor is the set of
tiles actually within the observation buffer of the line itself, not tiles
inside the line's bounding box: for a long, diagonal line the bounding box
can span most of the visible extent even though the true, buffered corridor
along the line is a thin strip, so using the bounding box would have made
long diagonal lines fail outright ("search corridor alone needs more area
tiles...") even when their real corridor easily fit within the 64-tile limit.
Without a selected line, an oversized extent still reports its usual "zoom in
and try again" error, since there is nothing to prioritise. Failed lookups
are not cached.
Head markers use the existing Canvas renderer, one marker per well, and build
popup/tooltip DOM only when opened rather than for every marker up front.
A newly uncached area or a very large/diagonal line's corridor can still take
a while to search even with bounded concurrency, since it is real BRO network
traffic (not merely reading cached tiles) and shares a small worker pool with
other background queries. If a line changes while an older location search
for a since-changed selection is still in flight, that older search's own
progress messages are suppressed (they belong to a stale generation), so the
map's borehole/head status lines instead show a live "Updating
borehole/head locations for the new selection (N s; waiting for an earlier
search to finish)..." message with a ticking elapsed time, instead of staying
frozen on a stale placeholder with no sign anything is still happening.

### Automatic background loading

Once a line has two or more vertices, the tool progressively loads whatever it
still needs without requiring any button press, resuming automatically each
time a step finishes and whenever nothing else currently has exclusive control
(no explicit action, such as **Analyze**, is in progress). The three local
models - geology (GeoTOP/REGIS section), salinity and the LHM fresh-salt
model - are requested together as soon as the line exists, in their own
server worker pool, so they never wait for BRO network searches. LHM (zarr)
runs alongside the others; geology and salinity (both compressed NetCDF) take
turns, which is faster than interleaving them. The groundwater head
measurements start at the same time: they run on their own server worker, so
they never queue behind the models or borelog/map-location searches, and
download up to four filter series in parallel. From the disk cache they take
a fraction of a second (the section needs only each filter's median; a small
summary is cached per filter so the full series is not even read). Once the
three models have finished (or failed), individual borehole lithology logs
within the observation buffer load, one request at a time.

When the line (or elevation window or buffer) changes while heads are still
downloading, the page stops waiting for the old request, cancels it on the
server (`DELETE /api/jobs/{job_id}`) and requests heads for the new line at
once. The cancelled job stops before its next series download; series it had
already downloaded stay in the disk cache and are reused if they lie within
the new corridor. Any other superseded background job is cancelled the same
way (a queued job never starts; a running model read finishes but its result
is discarded).
Borehole and head **locations** across the visible map extent load
independently of this sequence, as described above.

The server starts listening immediately and imports the scientific libraries
(and opens the LHM store) in a background warm-up thread, so the page and map
are available within seconds of starting; a model request sent during
warm-up simply waits for the imports to finish. Explicit buttons
(**Analyze**, **Load heads**, **Load salinity near cross-section**, **Load LHM
model**, lithology-log markers) remain available for an immediate, independent
reload of any single resource and are de-duplicated against an equivalent
background request already in flight, never issuing a second one. Changing
the line, elevation window or observation buffer resets and restarts the
sequence for the parts it invalidates; a resource that fails to load
automatically is not retried automatically again for the same selection, but
can always be retried with its explicit button.

None of these load buttons, **Analyze**, or the line-editing controls (**Undo**,
**Clear**, the elevation window, the observation buffer) are disabled while a
background or another explicit load is in progress, so you can press a button
to jump ahead of the queue (for example, forcing **Load LHM model** before
geology/salinity would otherwise reach it) or keep adjusting the line while
waiting, instead of the whole interface greying out until every resource has
loaded. Only cache-refresh actions (**Refresh head/geology/LHM cache**,
**Load DINOloket reference**) remain mutually exclusive with each other, since
they discard in-memory state a concurrent load could still be using.

### Persistent borehole/geology cache

Borehole locations, downloaded logs and model sections are cached independently
of head data in the Git-ignored `.cache\boreholes-geology.sqlite3`.
They use the same versioned, gzip-compressed JSON/SQLite storage and
generation-protected writes as the head cache, with **no automatic expiry**.

- BHR-G/BHR-GT/BHR-P location metadata is stored per source type and stable,
  RD-aligned 5 km tile. Cached tile locations are clipped to the current
  viewport and reprojected to the current transect; retrieving locations still
  never downloads logs. Empty successful tile responses can also be reused.
- On-demand borehole logs are stored by source type and BRO ID, including
  original lithological intervals, datum, reference elevation, review flags
  and limitations. Reuse recomputes chainage and true distance for the new line
  and still rejects boreholes outside its observation buffer.
- GeoTOP and REGIS results are cached separately by exact WGS84 transect
  vertices, elevation window, configured model path and (for GeoTOP) configured
  hydraulic-table paths. Repeating the same request after restart bypasses
  model file/OPeNDAP reads. Changing the line/window/configured paths needs a
  new source read; this is a section-result cache, not a national-model copy.
  One source's failure does not invalidate the other's successful cached result.

Only successful results are cached. Source/cache errors are reported and not
stored as empty successes. Results retain original `retrieved_at` and
`from_cache` provenance, shown in location popups, log details and model source
panels and included in JSON exports. A report's `created` timestamp refers to
report assembly, not freshness of cached source data.

Use **Refresh geology cache** to clear these entries and current
geological model/log results and reload visible borehole locations. Then
reload the section or individual logs to fetch fresh data. Ordinary reloads
reuse cached entries. This refresh does **not** clear groundwater heads,
salinity results or source datasets. Similarly, **Refresh head cache**
does not invalidate geology/boreholes.

Cached local-file contents and remote source changes are intentionally **not**
detected automatically under the selected manual-refresh policy. Replacing a
file at the same path or editing a hydraulic lookup table requires refreshing
the cache to update the same section. Cached results may remain available even
when their original source is currently inaccessible.

`POST /api/geology-cache/refresh` accepts `{}`, supports
`Prefer: respond-async`, and enforces the same local-origin policy as other
POST endpoints.

### Questions about visible data

The **Ask about the visible data** panel is currently hidden from the page (it is still
in the HTML, with `hidden`). When shown, it provides a question draft field.
AI-backed answering is deliberately **unavailable until an approved service
is configured**: **Ask AI (not configured)** is disabled, no chat endpoint is
called, and questions/data are not transmitted. The draft is browser-only
and is not persisted on reload. It is not a functioning local question-answer
engine or a substitute for an AI service.

The agreed future context scope is loaded visible-data summaries and the
current cross-section extent, not raw measurement series. Provider/model and
authentication configuration have been deferred; there are no credentials,
provider defaults or success-shaped placeholder answers.

### Persistent BRO head cache and refreshing

The cache is the Git-ignored SQLite file `.cache\bro-heads.sqlite3` in the
repository root. It stores versioned gzip-compressed JSON, not Python pickles:

- GMW location metadata in stable, RD-aligned 5 km tiles. Results are clipped
  to the requested map extent or true line corridor before availability checks.
- Complete per-well recent-dossier metadata, including successfully checked
  wells with no recent filters. Partial/error responses are not stored.
- DINO well locations per 5 km tile, per-well DINO filter metadata, and each
  downloaded DINO filter export (with its 2000-present levels).
- Each successfully normalized 2000-present well/filter head series, including
  timestamps, qualifiers, original screen/reference metadata, quality counts,
  median, monthly medians and original download cutoff.

There is **no time-based expiry**. A previously checked empty well, a new well
in a cached tile, changed screen/review metadata and new observations at a
cached filter will not be discovered until you refresh. Moving to a new line
reuses the per-filter download but recomputes distance/offset and flow
comparisons for that line; it never reuses the old transect projection.
Original `location_retrieved_at`, `metadata_retrieved_at` and head-series
`retrieved_at` are preserved in exports. `from_cache` identifies a reused
series. The report's creation/requested-period timestamps do not mean old
cached measurements have been refreshed.

Use **Refresh head cache** to invalidate all cached groundwater locations,
availability and head downloads (not salinity/geology/borehole data). It also
clears the in-memory metadata caches and current head results, and queues a
new visible-location search. Then use **Load heads** to
download updated series. Ordinary reload/location/analysis controls reuse the
cache; only the refresh button explicitly invalidates it. Cache errors are
logged/reported instead of silently falling back to apparently fresh data.
SQLite transactions protect concurrent writes; a generation token prevents
an already-running download from restoring an entry invalidated by refresh.

### DINOloket stratigraphic reference (depositional age and environment)

The sidebar's **Load DINOloket reference** button fetches and persists
formation-level descriptions from the live, officially maintained
[DINOloket stratigraphic nomenclator](https://www.dinoloket.nl/stratigrafische-nomenclator)
(Boven-Noordzee Groep: the Cenozoic succession covered by GeoTOP/REGIS). This
is the **only** network entry point for this data; ordinary section analysis
never fetches it and only reads the persisted cache. The cache is the
Git-ignored SQLite file `.cache\dino-nomenclator.sqlite3`, kept **indefinitely**
until you click the button again to refresh it (about 40 pages, one request
each, a few tens of seconds).

Once loaded, the **Depositional age and environment** panel in the
interpretation lists every GeoTOP/REGIS unit intersecting the current line and
elevation window, each with:

- DINOloket's own age statement (e.g. "Eemien.") plus, for well-established
  Quaternary/Neogene stage names only, a supplementary rounded ka BP/Ma BP
  range in parentheses. This range is **not** a numerical bound stated by
  DINOloket itself and is omitted for stage names not confidently translated.
- DINOloket's own depositional-environment description, in Dutch as published.
- A link to the formation's DINOloket page and, where available, its
  previously used (historical) names, directly from the nomenclator's own
  "Vorige benaming(en)" field.

Composite REGIS codes that combine multiple DINOloket formations (e.g.
Peize-Waalre) are shown as the combination of their constituent formations,
each labelled separately; a constituent missing from the cache is reported as
explicitly unresolved rather than guessed. Coastal dune and beach members of
the Naaldwijk Formation (not distinguished on DINOloket's formation page) use
a manually identified environment override while still inheriting the
formation's own age. If the reference has not been loaded yet, the panel
explains this instead of fabricating ages or environments.

`POST /api/nomenclator/refresh` accepts `{}`, supports
`Prefer: respond-async`, and enforces the same local-origin policy as other
POST endpoints; it is independent of the head and geology/borehole caches.

`POST /api/head-cache/refresh` accepts `{}`, enforces the same local-origin
policy as other POST endpoints and supports `Prefer: respond-async`.

The viewer sends `Prefer: respond-async` on data POST requests. The server
immediately returns HTTP 202 and a job ID; the client polls
`GET /api/jobs/{job_id}` for results, so slow internet lookups do not keep a
single HTTP request open. Each browser HTTP call has a 30-second timeout;
background jobs may run longer, with queued/running and elapsed-time updates.
HTTP and source errors are displayed, not substituted with empty success.
`DELETE /api/jobs/{job_id}` (local origin only) cancels a job the page no
longer needs; a cancelled job reports HTTP 409 with `"cancelled": true`.
The local server allows four background workers and up to sixteen retained
jobs; completed jobs expire after five minutes without polling or may be
evicted to make room. Model reads are serialized to protect their file readers,
but metadata lookups do not hold the model lock. Local chloride NetCDF reads
use the same lock as geological model reads, protecting the shared NetCDF
library from concurrent model access.

## Local NHI groundwater salinity

The application reads these files in place; it does not modify or upload them
(`config.toml`, `[paths]`):

- `chloride_3d`: the NHI interpolated 3D chloride NetCDF (`3dchloride_for_crosssections.nc`);
- `salinity_measurements`: the measurement GeoPackage (`xyzv_metingentotaal.gpkg`),
  layer `xyzv_metingentotaal`.

Without these paths the salinity view reports that it is not configured; switch it off with
`[sources] salinity = false` if you do not have the files.

The NetCDF variable is `3d-chloride`, with dimensions
`(percentile, layer, y, x)` and source distributions `p25`, `p50`, `p75`.
Its 250 m horizontal grid is in RD New (EPSG:28992); `z`, `top`, `bottom`
are nonuniform layer elevations in m NAP, positive upward. These coordinate
conventions and **mg/L** chloride units were confirmed with the data owner:
the file itself has no CRS/unit attributes. Values are multiplied by 0.001
to display **g/L**, matching the GeoPackage's explicit `Cl` / `g/L` fields.
No electrical-conductivity-to-chloride conversion is performed by the viewer.

Only the line's bounded horizontal subset and layers intersecting the requested
elevation window are loaded from disk, before nearest-cell section sampling.
This avoids inadvertently reading the entire 1.7 GB national array during
vectorized indexing. Samples use the existing approximately 100 m chainage,
not a claim of 100 m model resolution. Native vertical boundaries are retained,
with no interpolation in depth or extrapolation outside the source grid.
Missing/nonfinite and negative concentrations are not drawn.

API choice: installed iMOD Python `1.0.0.post1` exposes
`imod.select.cross_section_linestring(data, linestring)`, which constructs a
native cell-intersection section. The viewer already uses an xarray
`sample_grid` helper on a shared 100 m chainage. Reusing that public xarray
selection pattern preserves alignment across display modes and avoids a new
iMOD runtime dependency. A bounded `.isel(...).load()` precedes the shared
nearest selection, since direct vector selection on this contiguous NetCDF
can trigger a national-array read. No resampling of percentile distributions
or vertical layers is required.

The GeoPackage spatial index preselects the line bounding box plus buffer;
the true RD point-to-polyline distance, including endpoints, decides inclusion.
Coordinates must agree with the EPSG:28992 point geometry. Only records in the
elevation window (or with screens overlapping it) are included.

- `ANA`: laboratory/groundwater analysis, using source `median_val`.
- `AEM`, `BL`, `ECPT`, `SF`, `TEC`, `VES`: geophysical chloride estimates, using
  source `value`. Source typecodes are retained rather than merging their
  different methods.
- Only `parameter == "Cl"` and `unit == "g/L"` are accepted. Invalid values,
  unsupported codes and inconsistent coordinates are excluded with counts
  and explicit reasons. Missing/inconsistent screen intervals retain a valid
  point at source `z`, with a warning.
- Source feature IDs, dates, counts, source value field, screen elevations,
  projected chainage, off-line distance and warnings are included in export.
  Historical observations are intentionally included; the dataset is not a
  current-time salinity survey. Dense geophysical profiles are preserved as
  individual records, not averaged or interpolated a second time.

Colour bins are `<0.15`, `0.15-0.3`, `0.3-1`, `1-3`, `3-10`, `>=10` g/L chloride.
The summary groups these as fresh `<0.15`, brackish `0.15-1`, saline `>=1` g/L
and weights model coverage by sampled cross-sectional area, using clipped
layer thickness and chainage cell widths, not simply the number of cells.
No-data area is excluded from that denominator. These are display classes,
not drinking-water standards or total dissolved salinity. Source percentiles
are available on hover/export, not presented as measurement error bars.
Analyses and geophysics may have informed the interpolation, so agreement is
not independent validation. No temporal trend, unique fresh-salt interface,
current intrusion or density-corrected flow is inferred.

### Reading the percentile uncertainty overlay

The combined view keeps **p50 concentration colours** as the background and
overlays the chosen threshold's three cell-edge boundaries:

- **p25:** teal dashed line.
- **p50:** black solid line.
- **p75:** purple dotted line.
- **Diagonal hatching:** cells where `p25 < threshold <= p75`. Their chloride
  classification is sensitive to the source percentile choice.

The three line styles share one distance/elevation view, without alpha-blending
chloride colours into a misleading new concentration. Observations remain on
top. Coincident boundaries overlap; distinct stroke widths help retain their
styles. Hover on a cell to inspect all three values and `p75-p25`.

Boundaries are drawn only between adjacent valid, ordered percentile triplets
whose concentrations lie on opposite sides of the threshold. They are not
smoothed or interpolated and do not bridge missing cells or vertical gaps.
No boundary is added at the model/domain edge. Multiple crossings, lenses
and disconnected bodies are retained, rather than reduced to a single
"interface". An absent line can mean no threshold crossing, missing data or
a boundary outside the selected window; it does not mean zero uncertainty.

**Red crosshatching** identifies source cells where `p25 > p50` or `p50 > p75`.
These values remain unchanged in individual percentile views, tooltips and
exports: the application does not sort them and pretend they are valid
percentiles. **Grey dots** identify incomplete triplets. Such cells are excluded
from threshold boundaries and uncertainty statistics, with counts and warnings.
All-missing cells retain the plain no-data background.

The **Percentile uncertainty** analysis reports:

- Complete, ordered triplet coverage relative to valid p50 area.
- Area-weighted mean and cell range of the interquartile spread, `p75-p25`,
  in g/L.
- For each of 0.15, 1 and 5 g/L, the comparable area with all three percentiles
  below, with the interquartile range straddling, or all three at/above the
  threshold. Each row sums to 100%; exact threshold equality belongs to
  the at/above side.

These statistics refer to the full requested transect and elevation window,
not the current plot zoom or selected threshold control. Area weights use
clipped nonuniform layer thicknesses and chainage cell widths. Missing and
crossed cells are excluded from the comparable-area denominator. The JSON
includes the statistics, percentile ranges, coverage, diagnostics and warnings.

If these source labels are calibrated marginal percentiles, p25-p75 represents
the central 50% concentration range **at a cell**. It is not a 95% confidence
interval, a temporal range, a simultaneous spatial-probability envelope, or an
uncertainty in interface depth. Source calibration and spatial dependence are
not supplied, so area fractions must not be interpreted as intrusion
probabilities. Historical/sparse observations, geophysical conversion,
interpolation and 250 m grid support introduce uncertainty beyond the displayed
spread. Agreement with the plotted source observations is not independent
validation.

### Uncertainty in the 1 and 5 g/L boundary depth

The analysis separately reports the elevation of the **1 g/L** and **5 g/L**
threshold in each source percentile, and how far apart these boundaries are
vertically. Values are **m NAP**, not depth below the local ground surface:
no ground-surface elevation is supplied for this calculation.

For each sampled column and percentile, the method walks the source layers
from shallow to deep. A single below-to-at/above threshold transition between
adjacent, contiguous layers brackets a boundary. Its displayed elevation is
the shared cell edge, consistent with the plot. The adjacent source layer
centres supply a separate vertical resolution bracket; no sub-cell vertical
interpolation or smoothing is applied.

Only columns where all three percentile boundaries are single and bracketed
are compared. Columns with missing/crossed triplets, internal gaps, multiple
transitions (lenses or reversals), threshold already exceeded in the uppermost
valid layer, or threshold not reached in the deepest valid layer are explicitly
unresolved. Values above/below the selected elevation window are not
extrapolated. Leading/trailing no-data cells do not establish conditions at
the land surface or at greater depth. Deepening the window may resolve a
previously unbracketed boundary or reveal further transitions.

For each threshold the table and discussion give:

- The fraction of transect length with comparable boundaries, using chainage
  cell widths rather than the number of columns.
- The p50 boundary-elevation range over that comparable portion.
- Length-weighted median and min/max vertical separation of the three
  percentile boundaries: their deepest-to-shallowest elevation difference.
- The length-weighted median width of the combined source-layer-centre
  brackets, retaining native vertical grid limitations.
- Unresolved reasons/counts, counted separately per percentile and column.
  Complete per-column boundaries, brackets and status are exported under
  `uncertainty.boundary_depths`.

This expresses **boundary-depth sensitivity to the percentile concentration
fields**, not p25/p75 quantiles of interface depth or a statistical confidence
interval. Marginal concentration percentiles cannot be converted into a
calibrated depth probability distribution without spatial/depth dependence
information. A zero percentile separation can simply mean all fields cross
within the same thick layer: the source-grid bracket can still be wide.
Multiple crossings may make a unique interface inappropriate, and comparable
columns can be a selected subset; always read the reported coverage.

`POST /api/salinity` accepts the standard `coordinates`, `top`, `bottom`,
`buffer_m` payload and supports `Prefer: respond-async`. Model and observation
failures are logged and reported separately; one missing source does not hide
the other.

`POST /api/salinity-locations` accepts geographic `bounds` (`west`, `south`,
`east`, `north`) and supports the same background protocol. It uses the
GeoPackage spatial index, clips results to the actual geographic viewport,
validates CRS/coordinate/method/parameter metadata and groups site records.
Only site coordinates, method codes and source elevations are read; invalid
location records are excluded with explicit counts/reasons. No observation
buffer or elevation-window restriction is applied. Cached locations are reused
for unchanged bounds; manual reload clears that cache. Stale results cannot
replace a changed viewport or disabled-layer status, and errors appear beside
the map without blocking other sources.

## LHM fresh-salt model

Source data is the LHM4.1-ZZ "V35kpslr" transient fresh-salt model run,
provided locally as iMOD IDF rasters plus a layer-geometry NetCDF, all on the
national 250 m RD grid:

- the run folder (`[paths] lhm_dir`): `head_zh\`,
  `head_fresh_zh\`, `conc_zh\`: per-layer (1-39) head, freshwater-equivalent
  head and chloride concentration IDFs, one set of 39 files per available
  year/timestep (e.g. 2000, 2020, 2078, 2129, 2205, 2277).
- `...\bdgfrf_zh\`, `bdgfff_zh\`, `bdgflf_zh\`: per-layer face fluxes (x, y
  and vertical), used to derive streamlines; also per available year.
- `top_bot.nc` (`[paths] lhm_topbot`): each layer's top/bottom elevation
  (m NAP), spatially varying; layer values at or above 90 m NAP are this
  model's own placeholder for an inactive/pinched-out layer at that position
  and are treated as missing, never interpreted as a real elevation. This
  grid is time/scenario-independent and is kept at its own, separate,
  unrelated location rather than under the transient run's folder.

`imod.idf.open`'s default `{name}_{time}_l{layer}` filename pattern parses
both the timestep and the layer from one glob covering every available file
of a variable, yielding a single (time, layer, y, x) array; a specific
request selects the (layer, y, x) slice nearest to its requested **year**
(default 2020). Because this run's years span 2000-2277 - exceeding the
valid range of `numpy.datetime64[ns]` (roughly 1678-2262) - every read
explicitly requests `cftime.DatetimeProlepticGregorian` time encoding
(`use_cftime=True`), consistently for every year, not only the out-of-range
ones. `head_fresh_zh` is assumed (by direct analogy with the equivalent
local "head_fresh" folder, not independently verified against the live
share) to repeat its time/layer suffix twice with different digit counts,
which confuses `imod.idf.open`'s automatic multi-file grouping; it is read
one (year, layer) file at a time instead, using the already-resolved year
from `head_zh` - see `lhm_model._open_head_fresh_idf`'s docstring. If this
naming assumption is wrong, `head_fresh_zh` fails with an informative,
exact-path error rather than silently returning wrong data; every other
variable is unaffected by such a failure.

Set these locations in `config.toml` (`[paths] lhm_dir`, `lhm_topbot`, `lhm_zarr`); the
environment variables `LHM_DIR`, `LHM_TOPBOT_PATH` and `LHM_ZARR_DIR` still override them.

### Speeding up LHM loading with a converted zarr store

Each IDF file above covers the *entire* Netherlands at 250 m resolution for
one timestep, and `imod.idf.open` treats each file as a single, whole-grid
chunk. Sampling even a short local transect for one year therefore reads the
full national grid for every layer of every needed variable (head_zh,
head_fresh_zh, conc_zh, bdgfrf_zh, bdgfff_zh - roughly 1 GB combined per
year, plus the ~930 MB `top_bot.nc`), and this repeats on every newly drawn
line or year change since only final results are cached, not the raw grids
- this is the main cause of multi-minute LHM loads.

`convert_lhm_to_zarr.py` reads the source IDFs/NetCDF once (across every
available year) and writes a single, spatially- and time-re-chunked zarr
store (default ~25 km per spatial chunk side via `--chunk-cells`, one chunk
per timestep holding *all* layers of a tile, since a section always needs
every layer), so a local transect for one year only touches the handful of
chunks near it, not the whole country or every other year:

```powershell
pixi run convert-lhm
```

An existing zarr store with an unsuitable layout (e.g. one whole-country
chunk per layer) can be re-tiled directly, without the source IDFs:

```powershell
pixi run convert-lhm --rechunk-from <old store>.zarr --zarr-dir <new store>.zarr
```

The viewer currently reads `lhmzz_kpslr_tiled.zarr`, created this way
(~3 minutes): an LHM section for a new line or year takes about 1 s, against
8-14 s with the original whole-country chunks. Before computing streamlines,
the flux grids are clipped to the line's bounding box plus 1 km, so imod's
stream-function traversal never touches the rest of the country (identical
results, verified on real lines).

By default this reads from `[paths] lhm_dir` (the transient run) and writes to
`[paths] lhm_zarr` (override with `--lhm-dir`/`--zarr-dir`, or the
`LHM_DIR`/`LHM_ZARR_DIR` environment variables). It converts every simple-naming LHM
variable folder it finds under `LHM_DIR` (head_zh, conc_zh, bdgfrf_zh,
bdgfff_zh, bdgflf_zh, bdgdrn_zh, saltload_zh) plus head_fresh_zh (built
year-by-year from its own reader, since it cannot use the same one-glob
approach as the others), even though only the first 5 are currently read by
the app, in case the rest become useful later; each variable is independent,
so one with an unexpected layout is reported and skipped rather than
aborting the whole conversion. Re-run it whenever the source files change
(e.g. a new year is added), or to pick a different chunk size.

Once the zarr store exists at `[paths] lhm_zarr`, `lhm_model.py` prefers it
automatically for every subsequent request - no other configuration is
needed. If it is ever missing, unreadable, or lacks a particular variable or
year, that read falls back to the original IDFs/NetCDF transparently; this
is strictly an optional speed-up, never a hard requirement. The LHM
section's `source` field (and the on-page source/retrieval line) reports
which backend actually served a given request, and `from_zarr` in the JSON
confirms it explicitly.

All IDF reading and along-line sampling uses `imod-python`
(`imod.idf.open`, `imod.select.cross_section_linestring`), rather than a
custom reader, per explicit choice. A plain `import imod` is itself slow
(commonly tens of seconds, since it eagerly imports `numba`/`pyvista`-backed
submodules); it is therefore imported lazily on first LHM request, not at
server startup, so it never delays unrelated requests. Streamlines use
`imod.evaluate.streamfunction_linestring` (the stream-function/contouring
method from Olsthoorn, the same approach `imod.visualize.streamfunction`
uses for plotting): the projected horizontal flux is accumulated into a
stream function along the line, which is then contoured at evenly spaced
levels. Contour coordinates in fractional (position, layer-index) space are
mapped to actual (distance, elevation) by linearly interpolating between
adjacent layer-centre elevations at that position; a contour segment that
would cross an inactive/missing layer or leave the requested elevation
window is cut there rather than extrapolated. This is a qualitative
flow-direction visualisation, not a particle-tracking travel-time estimate,
and it does not represent flow perpendicular to the line.

Results are cached per exact line/elevation window in the Git-ignored SQLite
file `.cache\lhm-model.sqlite3`, kept indefinitely until **Refresh LHM
cache** is used (separate from the head, borehole/geology and DINOloket
caches). Source IDF/NetCDF file changes at the same configured path are not
detected automatically.

`POST /api/lhm-section` accepts the standard `coordinates`, `top`, `bottom`
payload and supports `Prefer: respond-async`. Background (`respond-async`)
LHM jobs run concurrently with section and salinity jobs; those two both read
compressed NetCDF and take turns, since interleaving them was measured to be
about three times slower than running them back to back. Only the synchronous
form shares `ANALYSIS_LOCK` (returning 409 while another synchronous query is
loading). `POST
/api/lhm-cache/refresh` accepts `{}` and clears only the LHM cache.

## Sources and offline behaviour

The application first tries the local files from `config.toml`:

- GeoTOP: `[paths] geotop_tiled`, then `geotop`
- REGIS: `[paths] regis_tiled`, then `regis`

and otherwise reads the national models online (OPeNDAP), which is slower.

The `*_tiled.nc` files are optional, faster copies written by
`retile_geology_netcdf.py` (`pixi run retile-geology geotop` / `regis`, run
once). The originals are chunked for map-style access (REGIS in full-width
row strips, GeoTOP in full-height column slices), so a cross-section needs to
decompress whole strips for every sample. The tiled copies hold only the
variables the viewer reads (REGIS top/bottom/kh/kv/kD/c, GeoTOP
lithok/strat), with every 50 x 50 cell (5 km) tile and all its layers/depths
in one chunk. A tiled copy is used only when it exists and covers the
request; otherwise the original file (and then OPeNDAP) is used as before.
The environment variables `GEOTOP_PATH`, `GEOTOP_TILED_PATH`, `REGIS_PATH` and
`REGIS_TILED_PATH` still override `config.toml`.

When a file is absent, its source independently falls back to public TNO
OPeNDAP at `https://dinodata.nl/opendap/GeoTOP/geotop.nc` or
`https://dinodata.nl/opendap/REGIS/REGIS.nc`. The response reports that fallback.
The same automatic fallback also applies when a local file *exists* but does
not cover the requested area: a local copy may be regionally clipped (e.g. to
the project area) rather than covering all of the Netherlands, so each
request checks the requested bounding box against that file's actual x/y
coordinate extent (determined once per file path and reused for later
requests) before using it. Moving the drawn line, or panning the map far
enough that the visible extent requires data outside that regional extent,
transparently switches that single request to the public OPeNDAP source
instead of silently returning empty/truncated data; the response's warnings
report the file's detected extent and that the public source was used.
An existing but unreadable/incompatible file produces an explicit error rather
than silently switching models. Source failures are logged and displayed; the
other model remains usable. No fabricated or demonstration geology is substituted.

The basemaps (OpenStreetMap, PDOK aerial photography, Esri World Imagery) and
Leaflet assets (unpkg.com) need internet, even
when model files are local. Those services receive normal asset/tile requests;
public model and BRO services receive the requested selection area. No LLM service or
API key is used. Drawn lines and interpretations are not uploaded to an AI service.
BRO location metadata is queried automatically for the visible map extent, or
refreshed with **Reload boreholes**. Lithological intervals
are requested only when a marker within the selected-line buffer is opened.
Geological
interpretations remain model-only; observations are not automatically used to
validate them. BHR-G, BHR-GT and BHR-P boreholes are all included; CPTs and
legacy DINO-only records (never migrated into BRO) are not.

## Paleogeographic maps (Vos et al.)

The paleogeographic maps of the Netherlands (P.C. Vos and co-authors; Deltares, RCE, TNO)
show the landscape at 13 moments, from 9000 BC to 2000 AD.

1. Tick **Paleogeography (Vos et al.)** in the **Map layers** panel. A **Paleogeography**
   panel opens on the map (movable and foldable like the other panels); it starts at
   2000 AD.
2. Step through the time slices with the slider or the arrow buttons. The **Legend**
   lists the landscape units that occur in the selected slice, in the published colours
   (`sld/paleogeografischekaarten_landschappen.sld`), plus the watercourses (dark blue
   lines; there are none for 9000 BC). The legend keeps the published Dutch unit names.
3. The paleogeography is drawn over the present-day basemap; the opacity slider sets how
   much of the basemap shows through. Any basemap can be used.
4. Resting the mouse on the map shows a tooltip with the unit under the cursor, with its
   legend colour (and the AHN ground level when that layer is shown too).

### Storage and tiling

The source shapefiles (about 350 MB, RD New) are slow to draw: single polygons have up to
~100,000 vertices and span tens of kilometres. `pixi run convert-paleo` converts them once
into a GeoPackage (`[paths] paleo_gpkg`; QGIS opens it too):

- reprojected to Web Mercator, the map's tile grid;
- three detail levels: simplified by 150 m for zoom 8 and lower, by 15 m for zoom 9-11,
  and full detail from zoom 12;
- every polygon and watercourse split along a regular grid (100, 25 and 5 km for the three
  levels), so a map tile reads only small pieces through the GeoPackage's spatial index;
- one table per time slice and level, plus `paleo_slices` with each slice's units.

Features without a `legenda` value (14 in 3850 BC, 44 in 5500 BC) are left out; an unknown
code stops the conversion. *Buitenland* (outside the Netherlands) is not filled.

The server draws 256-pixel PNG tiles from it on request (2x supersampled for smooth edges)
and keeps them in `paleo-tiles.sqlite3` in the cache folder. Tile URLs carry the
GeoPackage's version, so re-converting replaces both cached and browser-cached tiles.
Stop the explorer before re-converting: Windows cannot replace the GeoPackage while the
explorer has it open (the conversion then says so and keeps its result next to it).

## LHM model results on the map (present day)

Tick **LHM fresh-salt model (present day)** in the **Map layers** panel to show results of
the LHM4.1-ZZ run (V35kpslr) for 2020 on the map. Later model years are shown only in the
sections. A panel **LHM model (present day)** opens on the map (movable and foldable like
the other panels). In it you choose:

- **Colour map**: *Seepage / infiltration (base of layer 10)*, a head per aquifer, or
  *None*.
  - **Seepage / infiltration** is the vertical flow through the bottom of model layer 10,
    the resistant base of the Holocene cover. It is read from `bdgflf` and divided by the
    cell area (250 x 250 m), in mm/day. Blue is seepage (upward, positive). Orange to
    brown is infiltration (downward, negative).
  - **Heads** are in m NAP, as point-water heads (`head`), comparable to measured screen
    heads.
- **Isohypses (head contours)** for one aquifer, with an interval: *Automatic* (at most
  about 25 levels in view) or a fixed 0.1-5 m. They are contoured by the server for the
  area in view, again after each pan or zoom. Every fifth line is thicker, each level is
  labelled once, and hovering a line names its level.
- **Opacity** of the colour map.

The **Legend** lists the colour classes and the isohypse aquifer and interval. Resting the
mouse on the map shows the values under the cursor: seepage or infiltration, the head of
the coloured aquifer, and the head of the isohypse aquifer when that is a different one.

**Aquifers.** LHM has 39 model layers. They were grouped into aquifers from the model's
own conductivities (kh and kv per layer: national medians, and the share of cells where a
layer acts as an aquitard):

| Aquifer | Layers | Separated from the next by |
|---|---|---|
| (Holocene cover) | 1-9 | layer 10, base of the cover (kh ~0, c ~40 d) |
| 1st | 11-20 | layer 21 (c ~10 d, an aquitard in about half the country) |
| 2nd | 22-30 | layers 31-32 (main clay aquitard, c ~30-120 d) |
| 3rd | 33-35 | layer 36 (c ~110 d) |
| 4th | 37 | layer 38 (c ~90 d) |
| 5th | 39 | - |

Layers 16 and 26 are less permeable in places but are kept within their aquifer. The head
of an aquifer is the transmissivity-weighted mean (kh x thickness) of its layers' heads,
so thin or pinched-out layers count for little.

The map layer needs the converted zarr store (`[paths] lhm_zarr`). The first map request
reads the 2020 results and derives the national grids (about half a minute). The server
status shows this as "reading the model results, first time only". The grids are kept in
the cache folder (`lhm-map-<version>.npz`), so later starts open them at once. They are
derived again when the store changes.

## AHN ground level

The AHN (Actueel Hoogtebestand Nederland) comes from PDOK. It is switched on with
`[sources] ahn` and needs internet access.

- **Map layer.** Tick **AHN elevation (PDOK)** in the **Map layers** panel. It shows the
  bare-ground DTM (`dtm_05m`) in PDOK's colour scheme, semi-transparent over the basemap
  and under the paleogeography. PDOK renders it for the screen, so zoomed out each map
  pixel averages many metres of ground; zoomed in it shows the 0.5 m detail. The **Legend**
  lists a condensed selection of PDOK's 47 classes (-8 to 350 m NAP). Resting the mouse on
  the map shows the ground level under the cursor (m NAP, from the 0.5 m DTM) in a tooltip.
- **Sections.** Every drawn line also loads the ground level along it, drawn as a brown
  line in the geology, salinity and LHM sections. PDOK only offers the 0.5 m DTM, so the
  explorer asks its coverage service (WCS) for a coarser grid that the server averages:
  one sample every 5 m (lines longer than 20 km: 4000 samples, averaged over larger
  cells). The line is fetched in ~1 km pieces in parallel; a 17 km line takes about 1.5 s.
  Gaps in the line are places without AHN ground data, mostly buildings and water.

## Groundwater heads and flow interpretation

- Uses BRO GMW characteristics to find monitoring wells and the GMW-relations
  service to find their GLD dossiers. Dossier metadata is requested with an
  observation window in the year 9999; BRO returns research dates and flags
  without measurement points. The response is checked to ensure it contains
  no observations. Only dossiers whose research period overlaps 2000-present
  qualify for the map. A registered well or tube alone is not evidence of data.
  Registered dossiers without research dates are excluded. Other malformed,
  rejected or incomplete responses are reported explicitly.
- Dossier period metadata is cached per UTC retrieval date. Map availability
  describes the declared observation range: gaps and missing/invalid values
  may still leave no usable data within the requested recent period.
  Under-review wells/dossiers remain visible with a caution.
- Before downloading any head series, wells are filtered to the **true RD
  distance** from the entire selected line, including endpoints. HydroPandas
  0.20.2's `GroundwaterObs.from_bro` retrieves each selected well/tube with
  timezone-aware 2000-present bounds, EPSG:28992 coordinates, timezone
  retention and duplicate removal disabled. Responses are checked for matching
  well/tube identifiers, coordinates, NAP units and screen elevations.
- The median is calculated independently per filter from finite measurements
  between 2000-01-01 UTC and retrieval time. BRO qualifier `afgekeurd` is
  excluded from the median but retained in exported observations. Other
  qualifiers, missing values and duplicate timestamps are preserved and
  counted. Unknown/unapproved qualifiers, duplicates, empty series and missing
  screens produce warnings. There is no outlier removal, interpolation or gap
  filling. The displayed median is observation-weighted; dense sampling periods
  contribute more observations.
- All heads and screen elevations use metres NAP; timestamps are exported in
  UTC. Requested and actual coverage, source, retrieval time, quality counts,
  current screen top/bottom, tube top and ground level accompany the data.
  Historical screen/reference-level changes are not reconstructed.
- **DINOloket archive heads** (`[sources] dino_heads`, on by default; needs
  `heads`). TNO's legacy DINO groundwater archive still holds many series that
  BRO lacks: wells that were never registered in BRO, and BRO wells whose
  DINO-era measurements were never put into a BRO level dossier (BRO's
  dossier then often starts around 2021). In a 10 x 10 km test area near
  Gouda, BRO alone covered about a third of the filters with heads since 2000.
  The archive is frozen: most series end in 2011, the latest in 2020.
  - Wells come from the DINOloket map layer *Put met onderzoekgegevens*; a
    DINO well is the same well as the BRO well whose NITG code is its DINO
    number, and then takes that well's ID and coordinates.
  - DINOloket's *details* service (used by its own viewer) returns, for a
    batch of wells, each filter's number, screen and measurement period
    without measurements; that period decides whether it overlaps
    2000-present, like BRO's dossier metadata. Filter numbers can skip
    (e.g. 1, 3, 6). The measurements come from the per-filter CSV export
    (it has no date filter), downloaded on **Load heads** and cached with
    its 2000-present levels only.
  - A filter without a recent BRO dossier gets the DINO series (`source:
    dino`). A BRO filter with a recent dossier is extended with its DINO
    archive (`dino_nr`) for the years before its first BRO value only, so
    the two never overlap; reference levels are not cross-checked.
  - DINO levels (cm NAP) are converted to m NAP. They carry no quality
    qualifier (`dino-archive`); remarks such as *N* (no reading) are kept.
    Screen and reference levels come from the latest DINO metadata period.
    Every exported measurement records its `source` (BRO or DINO), and each
    filter its `source_counts`.
- The flow summary does **not** infer flow by comparing unrelated long-term
  medians. It compares monthly medians over at least three common measurement
  months. Lateral comparisons use the nearest eligible subsequent filter with
  overlapping screen elevations and at least 100 m projected separation.
  Vertical comparisons use adjacent non-overlapping screens in the same well.
  Gradients use projected distance along the line or screen-midpoint separation.
  Differences below 0.05 m are reported as unresolved; this is a display
  threshold, not a measurement-accuracy claim.
- Higher head indicates potential flow toward lower head only where hydraulically
  connected. Screen-depth overlap does not establish a shared aquifer.
  Pumping, seasonal sampling, unequal coverage, aquitards and salinity/density
  differences can invalidate simple interpretations. No density correction or
  flux estimate is applied. Insufficient comparable observations produce an
  explicit "cannot be resolved" summary.

## Borelogs and corings

- Uses the same BRO characteristics endpoints as GeoST, through a GeoST
  `BroApi` session, preserving the returned location metadata as well as IDs.
  Then `geost.bro_api_read` retrieves original lithological descriptions.
  Geographic BRO standardized locations follow their EPSG latitude/longitude
  axis order (4258/4326) and are transformed explicitly to RD.
- No `underReview` filter is applied: **geologisch booronderzoek in onderzoek**
  is included alongside other BHR-G records. This is a BRO investigation flag,
  not a separate registration-object type. Flagged map markers have an amber
  outline and an **in onderzoek** label; their logs show a caution. The original
  status is preserved as `under_review` (true/false/null when unknown) in locations
  and logs, including on-demand downloads and JSON exports. It does not imply
  that a lithological description is available.
- BRO location searches use the current visible map bounds, split into 5 km
  tiles to keep individual requests bounded. Locations across the entire extent
  are mapped, regardless of their distance from the selected line, and records
  under review are included. An extent requiring more than 64 tiles prompts the
  user to zoom in.
- Location searches never download lithological intervals. A marker can request
  its log only when it falls within the configured distance of a valid selected
  line. Its response is checked against the true line corridor by the server.
  Rejected or incomplete service responses are explicit errors, not an empty
  inventory.
- Locations are filtered by true distance to the line (including its
  endpoints). Their section locations use nearest-line chainage; off-line
  distances are displayed. Logs are not interpolated into continuous layers.
- GeoST interval `top`/`bottom` values are depths in metres below the reported
  borehole reference level, positive downward. Original soil descriptions and the
  `soilNameNEN5104` / `geotechnicalSoilName` classification field are retained.
- A NAP log is computed only if the original datum is NAP and its reference
  elevation is finite: elevation = reference elevation - depth. Known inclined
  logs are excluded from the NAP section. Inclination is not independently
  verified against survey data, so NAP projection otherwise assumes vertical logs.
  Unknown/non-NAP references are shown in individual depth logs only.
- The observed cross-section clips to the chosen NAP window. The selected
  individual depth log and interval table show the **full retrieved log**.
  Missing soil descriptions stay unclassified; gaps remain blank; overlapping
  intervals are preserved with a warning. Invalid depth intervals are excluded
  with an explicit count. Original numeric depths are retained without rounding
  in the JSON export.
- Colours are a display aid based on the final Dutch soil-name term (sand, clay,
  loam, peat or gravel). They do not convert the observations to GeoTOP classes;
  mixed/unknown descriptions remain available verbatim in the interval table.
- Failed searches are not reported as absence of boreholes. Sources are isolated:
  a failed source/object does not discard successfully retrieved logs from others.
  The separate source panel distinguishes complete, partial and failed requests.

## Hydraulic estimates

### GeoTOP Holocene cover

GeoTOP's public lithology NetCDF has no conductivity variables. Conductivity is
looked up by exact stratigraphic code/unit and lithology from the separately
supplied tables, never guessed from colour:

1. `[paths] geotop_k_table`: `TNO_2025_R10421_bijlage_B_Kh_Kv_volledig_gecontroleerd.csv`
   (`kv_m_per_d`, m/day; unit `"NU" + GeoST unit abbreviation`).
2. `[paths] geotop_k_table_legacy`: `GeoTOP_k_values_2.0.csv`
   (numeric `unit_nl`, `lithoclass`, `k_vertical`; m/day as confirmed by the user)
   for combinations absent from the first table.

Set these in `config.toml`; `GEOTOP_TNO_K_TABLE` / `GEOTOP_K_TABLE` still override. Files remain external and
are not copied into the repository. Table read/schema errors appear explicitly
without discarding the geological section.

Scope follows `TNO-2026-R10421` (*Hydraulische weerstandskaarten van de Holocene
deklaag in Nederland*, beta, 27 feb 2026) restricted to GeoTOP's own Holocene
classification (plus its Holocene channel generations); the report's additional
Pleistocene-age units grouped with the cover for regional mapping (e.g. Beegden/
Kreftenheye's Laag van Wijchen, Boxtel's Singraven member) are deliberately
excluded, per the user's narrower scope.

Depth-conditional rows in the TNO table (peat/"veen" rows whose remark reads
e.g. `"indien diepte >10 m NUNIBA"`) are resolved, not skipped: each voxel's
depth below an approximate ground surface — the top of the shallowest
classified GeoTOP voxel at that sampled position, since GeoTOP has no maaiveld
variable — is compared against the stated threshold, and either the row's own
`kv_m_per_d` or the named substitute unit's value is used accordingly. Both the
own-value and substituted-value outcomes appear as separate entries in the
lookup diagnostics, with a `depth_condition` note. A substitute unit missing
from the table, or a remark that does not match the documented pattern, remains
explicitly unresolved rather than guessed.

At each profile sample, the estimate is **c = sum(dz / kv)**, in days, over
classified Holocene voxels within the selected elevation window. Edge voxels
are clipped to the window. A total is returned only when all these voxels
have positive finite kv. Otherwise only the explicitly labelled matched-voxel
contribution is shown; it is **not the total resistance**. Source table, resolved
kv, unmatched/depth-conditional combinations and matched thickness are in the
JSON. The per-position total (`cover_resistance.resistance.samples`) is shown
both in the cross-section — as a shaded profile strip above the chart — and in
the GeoTOP voxel mouseover, in addition to the existing aggregate "Cover
hydraulics" panel. The window may truncate the cover, and nodata deposits are
not resolved. This is a deterministic model/lookup estimate, not a calibrated
leakage parameter.

### REGIS II layers

For each sampled layer, calculate **T = kh * b** (m2/day) and **c = b / kv**
(days) wherever the respective conductivity is available. The layer table shows
one full-layer estimate per T/c cell, leaving unavailable estimates blank.
Displayed hydraulic values use three significant digits. The JSON export retains
unrounded estimates for both:

- full-layer thickness `b = top - bottom`;
- thickness clipped to the selected elevation window.

Products/ratios are evaluated at each sample **before** calculating medians and
ranges, not by multiplying/dividing median inputs. Results include valid-sample
counts and per-sample values. Source `kD` and `c` are retained separately, not
relabelled as computed values. Conductivities in m/day or m/s are handled
explicitly; unsupported units produce warnings and block the affected calculation.
When kh/kv unit metadata is absent or blank, use the user-confirmed **m/d**
with an explicit source warning. Explicit source units always take precedence.
Missing/negative values
are excluded; zero kh gives zero T; zero kv does not produce a finite resistance.
Do not sum resistances or transmissivities across missing or unverified units.
The REGIS conductive-unit summary uses positive finite `kh` and does not require
source `kD` (which can be absent while calculated transmissivity is available).
When no usable `kh` exists, intersecting layer geometry is still displayed and
the summary explicitly distinguishes missing hydraulic coverage from no layers.
The source panel also reports whether each of `kh` and `kv` was loaded, its
effective units, and valid/total visible layer-position sample counts. A loaded
variable with no usable samples is distinct from an absent variable. Missing
unit metadata does not hide raw conductivity values or block T/c calculations:
the confirmed m/d fallback is recorded as `units_source` in hydraulic coverage,
alongside the original `source_units`. This fallback applies only to REGIS kh/kv,
not source kD/c or GeoTOP conductivity tables.

## Interpretation contract

- The shared figure is a visual overlay, not a merged geological model. GeoTOP
  covers REGIS wherever a GeoTOP class is present; nodata remains transparent.
  Observed columns cover both models only at their projected positions and
  reported intervals. Loading models or borelogs in either order redraws the
  same shared figure; either source can also be viewed alone. Source tables
  and individual borehole depth logs remain available separately.
- In **lithology** mode, explicit REGIS `z<number>` units (aquifers) are coloured
  sand and `k<number>` units (aquitards) clay. This is a simplified display based
  on REGIS hydrogeological unit coding, not a measured lithological classification
  or a new estimate of hydraulic connectivity. Complex (`c`), peat and other
  non-z/k units remain unclassified grey, rather than being guessed from their
  hydraulic properties. The response retains `hydrogeological_type`, original
  layer IDs and hydraulic properties. In **stratigraphy** mode REGIS layers have
  unit-specific colours. Borehole columns retain observed lithology in both modes.
- WGS84 map vertices are transformed explicitly to RD New (EPSG:28992).
  Each model is sampled separately at its own nearest cell. No cross-model
  interpolation or merging of stratigraphic contacts is performed.
- GeoTOP's most-likely `lithok` and `strat` classes are retained. Class names and
  Holocene groups, including the channel units, use GeoST metadata. Unknown
  stratigraphic codes remain untranslated rather than being assigned a formation.
  Common formation abbreviations are expanded for readability; composite units
  remain composite. See the [TNO nomenclator](https://www.dinoloket.nl/stratigrafische-nomenclator).
  Depositional environments are not inferred.
- Holocene cover thickness sums classified Holocene voxels at each sample.
  It does **not** establish continuous confinement. Lithology percentages exclude
  missing/unclassified voxels, and refer to the selected elevation window.
- Thicknesses are clipped to that window and reported as medians and ranges
  **where present**. They are not necessarily full formation thicknesses.
  Repeated nearest cells are included, so these are along-transect statistics,
  not independent observations or areal estimates.
- REGIS retains tops, bottoms, layer IDs and available `kh`, `kv`, `kD`, `c`
  properties with source units. Original layer geometry is retained even when
  the plotted section is clipped. REGIS `c` is read as numeric, not a timedelta.
  Conductive-unit thickness summaries require available positive `kh`, not just a layer name.
  Summed sublayers per formation are **not** automatically described as a single
  aquifer; intervening aquitards and pinch-outs must be inspected.
- Missing/above-ground/outside-grid cells remain blank. GeoTOP's requested
  elevation range can extend below its model base; REGIS is the independent
  deeper model. Source resolution is reported, not assumed.
- No borehole comparison, probabilistic confidence calculation or hydraulic
  connectivity verification is performed.

## API selection and testing

This viewer targets the verified GeoST 0.4.1 API:
`GeoTop.from_netcdf` / `GeoTop.from_opendap`. The top-level model readers in the
older analysis script are not present in this version. GeoST 0.4.1 does not
provide a REGIS reader, so REGIS uses xarray with the actual dataset variable
names (`bottom`, with `bot` supported for compatible snapshots).
The layer axis is detected from the top/bottom dimensions rather than assuming
it is called `layer`; a coordinate containing the original layer IDs is required.

iMOD 1.0.0.post1 is installed in the development environment, but importing it
did not complete during the API check, and no repository API-preferences document
was available. The viewer therefore uses xarray's public vectorised nearest-cell
selection, a simpler contract for returning labelled sample arrays without
introducing a MODFLOW dependency. Coordinates, nodata, dtype, units, clipping,
source errors and HTTP validation have focused offline regression tests:

```powershell
pixi run test
```

The dependency-free JavaScript regression checks use Node.js:

```powershell
pixi run test-viewer
```

They exercise immediate map creation, parallel background metadata jobs,
interactive controls during lookups, head-versus-screen plot coordinates and
background error reporting using explicitly synthetic fixtures.

Live validation additionally requires access to the model sources; the unit tests
use clearly labelled synthetic fixtures and never present them as real geology.
