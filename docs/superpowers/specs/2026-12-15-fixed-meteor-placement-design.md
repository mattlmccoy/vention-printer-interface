# Placement without touching Meteor's Image X/Y — design (2026-12-15)

## Why
Matt sets Meteor's image position once in MetIndustrial (Image X = 355 mm, Image Y = 0). VPI
rewriting Image X per print (the "set Meteor's Image X at print start" box, "Meteor's Image X
differs", the ruler writing its own Image X) is confusing and fragile. Decision (Matt,
2026-12-15): **VPI never writes Meteor's ImagePositions.** It reads them and accounts for them.

## What changes
1. **Meteor's image position is read, not written.** Settings › Placement shows Meteor's Image X/Y
   (read from Meteor's calibration, refreshed on each read). No code path calls
   `UpdateCalibration(ImagePositions=…)` any more. The auto checkbox and "Image X differs"
   line go away.
2. **The ruler prints at Meteor's Image X, unpadded.** Its 0 is the page middle (0.58.0), so the
   reading is independent of which page end prints first. Saving stores `pd_to_edge_mm`
   (where the PD-to-edge distance puts the page start), computed with Meteor's Image X as read
   at ruler-print time — the same formula as today, nothing written to Meteor.
3. **Each part is moved along the scan by a blank lead margin.** At print start VPI computes
   `lead = pd_to_edge + part_x − Image X (true mm)` (part_x = where the part's leading edge
   should sit in the cylinder; default centered). It writes a padded copy of the job's pages
   (lead mm of blank columns on the end of the page that prints first) and queues that copy on
   Meteor. lead < 0 → refused with "lower Image X in MetIndustrial by ≥ N mm".
4. **Across the head (Y):** unchanged — Meteor already centers each page (`yoffsetmode centre`);
   the head-to-cylinder offset is a single Image Y in MetIndustrial (Matt's).

## Calls made (correct me)
- **Which page end prints first:** the TIFF's last column (evidence: unrotated pages printed
  upside down; the head jets from home toward 900). The first powder print verifies it — the part
  must land centered; if it lands mirrored by 2×lead, flip one constant.
- **Padded copies** go in `<operator data>/placed/<job>__lead<mm>/` (outside the Hot Folder so
  MetPrint's folder watch doesn't pick them up), reused while the lead is unchanged. Writing is
  ~0.4 s/page with the RIP's writer, so a 640-page job takes minutes the first time; the console
  shows progress and the print waits for it.
- The ruler's existing saved value (385 mm, from an upside-down reading) should be re-measured.

## Not in this change
A cross-head (Y) ruler; flipped-layout specifics beyond using its own saved geometry.
