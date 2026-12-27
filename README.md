# SAI Travel Wrapped 2026

Generate a vertical MP4 travel recap from a Google Takeout **My Activity** Maps HTML export.

## What it does

- Extracts 2026 Google Maps directions entries from `MyActivity.html`.
- Removes repeated identical direction searches on the same date.
- Geocodes route endpoints with OpenStreetMap Nominatim.
- Requests road-following route geometry and distance from the OSRM routing service.
- Renders a real OpenStreetMap basemap with animated, coloured road routes.
- Exports an MP4 and a JSON route audit through GitHub Actions artifacts.

## Important accuracy note

This input is **Maps search/directions history, not Google Maps Timeline GPS history**. A saved directions search does not prove that the trip was taken. For entries whose origin is shown as “Current location”, the export may only provide a device-area coordinate; those origins are approximate. Therefore the total is an **estimated sum of unique mapped route searches**, not verified actual distance travelled. It may omit trips and must not be represented as GPS mileage.

## Privacy — read before uploading

Google Maps exports can reveal home, work, and sensitive locations. Change this repository to **Private** before uploading your export. Do not commit the HTML export to a public repository. The workflow artifact also contains derived location data; download it privately and delete it when no longer needed.

## Run with GitHub Actions

1. Set this repository to **Private** in GitHub repository Settings → General → Danger Zone → Change visibility.
2. Upload your Google Takeout file as `data/MyActivity.html` using **Add file → Upload files**.
3. Open **Actions → Generate 2026 Travel Wrapped → Run workflow**.
4. When the run completes, download the `SAI-Travel-Wrapped-2026` artifact. It contains:
   - `SAI_Travel_Wrapped_2026.mp4`
   - `routes_2026.json` (route-by-route audit with estimated kilometres)

## Local run

```bash
python -m pip install -r requirements.txt
python src/travel_wrapped.py --input data/MyActivity.html
```

The public Nominatim and OSRM services are used for geocoding and road routing. Their availability and coverage can vary. Map tiles are from OpenStreetMap-compatible Carto basemap tiles.
