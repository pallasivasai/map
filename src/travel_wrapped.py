import argparse
import html
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import unquote, urlparse

import imageio.v2 as imageio
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import requests
from bs4 import BeautifulSoup
from geopy.geocoders import Nominatim
from shapely.geometry import LineString, Point
import geopandas as gpd
import contextily as ctx

YEAR = 2026
UA = "SAI-Travel-Wrapped/1.0 (personal travel recap)"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA})


def parse_date(text):
    text = " ".join(text.split())
    for fmt in ("%b %d, %Y, %I:%M:%S %p IST", "%b %d, %Y, %I:%M %p IST",
                "%b %d, %Y, %I:%M:%S %p", "%b %d, %Y, %I:%M %p"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def extract_activity(html_path):
    soup = BeautifulSoup(open(html_path, encoding="utf-8").read(), "html.parser")
    rows = []
    for card in soup.select("div.outer-cell"):
        body = card.select_one(".content-cell")
        if not body:
            continue
        text = " ".join(body.get_text(" ", strip=True).split())
        if "Directions to" not in text:
            continue
        date_match = re.search(
            r"([A-Z][a-z]{2} \d{1,2}, 2026, \d{1,2}:\d{2}(?::\d{2})? ?[AP]M IST)",
            text
        )
        if not date_match:
            continue
        dt = parse_date(date_match.group(1))
        if not dt or dt.year != YEAR:
            continue
        a = body.find("a", href=re.compile(r"google\.[^/]+/maps/dir"))
        if not a:
            continue
        href = html.unescape(a.get("href", ""))
        path = unquote(urlparse(href).path)
        tail = path.split("/dir/", 1)[-1]
        parts = [unquote(x.replace("+", " ")) for x in tail.split("/") if x]
        # Google Takeout links encode origin/destination in /dir/origin/destination.
        # /dir//destination means origin was "Current location", not a known route start.
        if len(parts) >= 2:
            origin, destination = parts[0], parts[1]
        elif len(parts) == 1:
            origin, destination = "", parts[0]
        else:
            continue
        # Use the device-area coordinate stored by Google only as an approximate
        # starting point when the directions URL has no explicit origin.
        origin_coord = None
        if not origin:
            loc = card.find("a", href=re.compile(r"maps/@\?api=1.*center="))
            if loc:
                m = re.search(r"center=(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", loc.get("href", ""))
                if m:
                    origin_coord = (float(m.group(1)), float(m.group(2)))
        # Ignore empty destinations and malformed entries.
        if not destination:
            continue
        rows.append({
            "date": dt.strftime("%Y-%m-%d"),
            "origin": origin,
            "destination": destination,
            "origin_coord": origin_coord,
            "origin_is_approx": not bool(origin),
        })
    # De-duplicate identical direction searches on the same date.
    unique = {}
    for r in rows:
        key = (r["date"], r["origin"].lower(), r["destination"].lower(),
               tuple(r["origin_coord"]) if r["origin_coord"] else None)
        unique[key] = r
    return sorted(unique.values(), key=lambda x: x["date"])


def geocode_place(geolocator, query):
    if not query:
        return None
    try:
        loc = geolocator.geocode(query + ", India", timeout=25)
        time.sleep(1.1)  # Respect the public Nominatim service usage policy.
        if loc:
            return (loc.longitude, loc.latitude)
    except Exception as e:
        print("Geocoding failed:", query, str(e)[:160])
    return None


def road_route(start, end):
    # OSRM returns a road-following route geometry and road distance in metres.
    url = ("https://router.project-osrm.org/route/v1/driving/"
           f"{start[0]},{start[1]};{end[0]},{end[1]}")
    try:
        r = SESSION.get(url, params={"overview": "full", "geometries": "geojson"}, timeout=45)
        r.raise_for_status()
        data = r.json()
        if data.get("code") == "Ok" and data.get("routes"):
            route = data["routes"][0]
            return route["geometry"]["coordinates"], route["distance"] / 1000
    except Exception as e:
        print("Routing failed:", str(e)[:160])
    return None, None


def build_routes(records):
    geolocator = Nominatim(user_agent=UA, timeout=25)
    output = []
    cache = {}
    for i, r in enumerate(records, 1):
        start = r["origin_coord"]
        if start is None and r["origin"]:
            key = r["origin"].lower()
            if key not in cache:
                cache[key] = geocode_place(geolocator, r["origin"])
            start = cache[key]
        end_key = r["destination"].lower()
        if end_key not in cache:
            cache[end_key] = geocode_place(geolocator, r["destination"])
        end = cache[end_key]
        if not start or not end:
            print(f"Skipping route {i}: unable to locate both endpoints")
            continue
        coords, km = road_route(start, end)
        if not coords or not km:
            continue
        output.append({
            **r, "geometry": coords, "km": km,
            "start": start, "end": end,
            "confidence": "approximate-origin" if r["origin_is_approx"] else "mapped-endpoints"
        })
        print(f"{i}/{len(records)} {r['origin'] or 'Current area'} -> {r['destination']}: {km:.1f} km")
        time.sleep(0.25)
    return output


def render_video(routes, out_path, fps=24):
    if not routes:
        raise RuntimeError("No 2026 road routes could be mapped. Check the input export.")
    all_xy = [xy for r in routes for xy in r["geometry"]]
    xs, ys = zip(*all_xy)
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    dx, dy = max(maxx-minx, 0.15), max(maxy-miny, 0.15)
    pad_x, pad_y = dx * 0.12, dy * 0.12
    bounds = (minx-pad_x, miny-pad_y, maxx+pad_x, maxy+pad_y)

    # Build a real OpenStreetMap road/town basemap in Web Mercator.
    line_gdf = gpd.GeoDataFrame(
        {"id": range(len(routes))},
        geometry=[LineString(r["geometry"]) for r in routes],
        crs="EPSG:4326"
    ).to_crs(epsg=3857)
    minx2, miny2, maxx2, maxy2 = line_gdf.total_bounds
    padx, pady = (maxx2-minx2)*0.10 or 10000, (maxy2-miny2)*0.10 or 10000
    xlim = (minx2-padx, maxx2+padx)
    ylim = (miny2-pady, maxy2+pady)

    fig = plt.figure(figsize=(7.2, 12.8), dpi=100, facecolor="#08111d")
    ax = fig.add_axes([0.02, 0.13, 0.96, 0.80])
    ax.set_facecolor("#101d2a")
    ax.set_xlim(*xlim); ax.set_ylim(*ylim)
    try:
        ctx.add_basemap(ax, source=ctx.providers.CartoDB.DarkMatter, crs="EPSG:3857",
                        attribution=False, zoom="auto")
    except Exception as e:
        print("Basemap tiles unavailable; falling back to a plain geographic canvas:", e)
    ax.set_axis_off()
    fig.text(0.07, 0.965, "2026", color="white", fontsize=22, weight="bold")
    fig.text(0.07, 0.925, "MY YEAR ON THE MAP", color="#9fb4c8", fontsize=10, weight="bold")
    total_km = sum(r["km"] for r in routes)
    fig.text(0.07, 0.055, f"{total_km:,.0f} km", color="white", fontsize=28, weight="bold")
    fig.text(0.07, 0.025, "Estimated road distance from saved directions • not GPS mileage",
             color="#a8b7c8", fontsize=7)
    fig.text(0.68, 0.025, "© OpenStreetMap contributors • Carto",
             color="#a8b7c8", fontsize=6, ha="right")

    colors = ["#31d6ff", "#ffb347", "#c792ea", "#7ee787", "#ff6b8a", "#f7df6b"]
    # Reveal one road route at a time, preserving its true road-following geometry.
    frames_per_route = max(18, int(6 * fps / max(1, min(len(routes), 8))))
    with imageio.get_writer(out_path, fps=fps, codec="libx264", quality=8,
                            macro_block_size=1) as writer:
        for idx, route in enumerate(routes):
            coords = np.asarray(route["geometry"])
            line = LineString(coords).coords
            line = np.asarray(list(line))
            color = colors[idx % len(colors)]
            steps = np.linspace(2, len(line), frames_per_route).astype(int)
            for n in steps:
                dynamic = []
                dynamic.extend(ax.plot(line[:n, 0], line[:n, 1], color=color, linewidth=2.8,
                                       alpha=0.95, solid_capstyle="round"))
                dynamic.append(ax.scatter([line[n-1, 0]], [line[n-1, 1]], s=25, color=color,
                                          edgecolors="white", linewidths=0.5, zorder=10))
                dynamic.append(fig.text(0.07, 0.875,
                                        f"{route['date']}  •  {idx+1}/{len(routes)}",
                                        color="#d6e3f0", fontsize=9))
                dynamic.append(fig.text(0.07, 0.845,
                                        f"{route['origin'] or 'Current area'}  →  {route['destination']}"[:68],
                                        color="white", fontsize=8))
                fig.canvas.draw()
                frame = np.asarray(fig.canvas.buffer_rgba())[:, :, :3]
                writer.append_data(frame)
                # Remove only the dynamic artists from this frame.
                for artist in dynamic:
                    artist.remove()
            # Keep each completed trip on the map while the next trip animates.
            ax.plot(line[:, 0], line[:, 1], color=color, linewidth=2.2,
                    alpha=0.82, solid_capstyle="round")
            ax.scatter([line[0, 0], line[-1, 0]], [line[0, 1], line[-1, 1]],
                       s=14, color=color, edgecolors="white", linewidths=0.4, zorder=8)
    plt.close(fig)
    print("Video saved:", out_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="data/MyActivity.html")
    parser.add_argument("--output", default="output/SAI_Travel_Wrapped_2026.mp4")
    args = parser.parse_args()
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    records = extract_activity(args.input)
    print(f"2026 directions found after same-day deduplication: {len(records)}")
    routes = build_routes(records)
    with open("output/routes_2026.json", "w", encoding="utf-8") as f:
        json.dump(routes, f, ensure_ascii=False, indent=2)
    print(f"Mapped road routes: {len(routes)}")
    print(f"Estimated mapped road distance: {sum(r['km'] for r in routes):,.1f} km")
    render_video(routes, args.output)


if __name__ == "__main__":
    main()
