import { useEffect, useRef, useState } from "react";
import { getOpenSkyData } from "../../live_flight_info/opensky";
import { AIRPORTS, distanceKm, flightToCallsign } from "../utils/airports";

// Each check costs OpenSky credits, so we only check every 2 minutes.
const POLL_SECONDS = 120;

// If the route is known, the first search covers it plus this many degrees of margin.
// If it isn't, the first search covers the whole world (a few credits), after which
// we only search a small box around the plane (1 credit).
const ROUTE_MARGIN = 8;
const NEAR_PLANE_BOX = 2;

// "Landed" when the plane disappears (transponder off) below this height, near its destination.
const LANDING_MAX_FT = 13000;
const LANDING_MAX_KM = 200;
const ON_GROUND_NEAR_KM = 30;

function routeBox(from, to) {
  return {
    lamin: Math.min(from.lat, to.lat) - ROUTE_MARGIN,
    lamax: Math.max(from.lat, to.lat) + ROUTE_MARGIN,
    lomin: Math.min(from.lon, to.lon) - ROUTE_MARGIN,
    lomax: Math.max(from.lon, to.lon) + ROUTE_MARGIN,
  };
}

function boxAround(lat, lon) {
  return {
    lamin: lat - NEAR_PLANE_BOX,
    lamax: lat + NEAR_PLANE_BOX,
    lomin: lon - NEAR_PLANE_BOX,
    lomax: lon + NEAR_PLANE_BOX,
  };
}

// ---- last sighting, kept per trip so a reload (or the plane vanishing) doesn't lose it ----

const seenKey = (tripId) => `anga_seen_${tripId}`;

function loadSeen(tripId) {
  try {
    const seen = JSON.parse(localStorage.getItem(seenKey(tripId)));
    return seen ? { ...seen, updatedAt: new Date(seen.updatedAt) } : null;
  } catch {
    return null;
  }
}

function saveSeen(tripId, seen) {
  try {
    localStorage.setItem(seenKey(tripId), JSON.stringify(seen));
  } catch {
    /* storage blocked: we just won't remember it */
  }
}

const trailKey = (tripId) => `anga_trail_${tripId}`;
const MAX_TRAIL_POINTS = 600;
const SEED_POINTS = 150;
const MIN_STEP_DEG = 0.01;

function loadTrail(tripId) {
  try {
    const trail = JSON.parse(localStorage.getItem(trailKey(tripId)));
    return Array.isArray(trail) ? trail : [];
  } catch {
    return [];
  }
}

function saveTrail(tripId, trail) {
  try {
    localStorage.setItem(trailKey(tripId), JSON.stringify(trail));
  } catch {
    /* storage blocked */
  }
}

function addToTrail(trail, point) {
  const last = trail[trail.length - 1];
  const moved = !last || Math.abs(last.lat - point.lat) >= MIN_STEP_DEG || Math.abs(last.lon - point.lon) >= MIN_STEP_DEG;
  return moved ? [...trail, point].slice(-MAX_TRAIL_POINTS) : trail;
}

async function fetchPastTrack(icao24) {
  const data = await getOpenSkyData({ icao24 }, "track");
  const path = (Array.isArray(data?.path) ? data.path : []).filter(
    (p) => p[1] !== null && p[2] !== null && !p[5]
  );
  const step = Math.max(1, Math.ceil(path.length / SEED_POINTS));
  return path
    .filter((_, i) => i % step === 0)
    .map((p) => ({
      lat: p[1],
      lon: p[2],
      altitudeFt: p[3] === null ? null : Math.round(p[3] * 3.281),
      t: p[0] * 1000,
    }));
}

// Where is this flight in its journey?
//   "in_air" | "landed" | "not_departed" | "unknown" (not visible, and we can't tell why)
function decidePhase(sample, seen, to) {
  if (sample) {
    if (!sample.onGround) return "in_air";
    const nearDestination = to && distanceKm(sample.lat, sample.lon, to.lat, to.lon) < ON_GROUND_NEAR_KM;
    return seen?.wasAirborne || nearDestination ? "landed" : "not_departed";
  }
  // Planes drop off OpenSky once they land and switch off, so "it was flying, now it's gone
  // low down near where it was going" counts as landed.
  if (seen?.wasAirborne && to) {
    const low = seen.altitudeFt === null || seen.altitudeFt < LANDING_MAX_FT;
    if (low && distanceKm(seen.lat, seen.lon, to.lat, to.lon) < LANDING_MAX_KM) return "landed";
  }
  return "unknown";
}

// Looks for one flight on OpenSky by its flight number (callsign) and returns where the plane is.
// Only searches while `enabled` is true (flight day, not landed yet).
// status: "idle" | "searching" | "found" | "not-found" | "error"
export function useLiveFlight({ tripId, flightNumber, originCode, destinationCode, enabled }) {
  const from = AIRPORTS[originCode];
  const to = AIRPORTS[destinationCode];
  const canSearch = Boolean(enabled && tripId && flightNumber);

  const [live, setLive] = useState(null);
  const [seen, setSeen] = useState(() => loadSeen(tripId));
  const [status, setStatus] = useState("searching");
  const [phase, setPhase] = useState(() => decidePhase(null, loadSeen(tripId), to));
  const seenRef = useRef(seen);
  const [trail, setTrail] = useState(() => loadTrail(tripId));
  const trailRef = useRef(trail);
  const seededRef = useRef(false);

  useEffect(() => {
    if (!canSearch) return;

    let stopped = false;
    const callsign = flightToCallsign(flightNumber);
    const wholeRoute = () => (from && to ? routeBox(from, to) : {}); // {} = the whole world
    let box = wholeRoute();

    async function check() {
      try {
        // callsign lets the backend look this one flight up directly (adsb.lol first, OpenSky as the fallback)
        const planes = await getOpenSkyData({ ...box, callsign }, "states");
        if (stopped) return;

        // If two aircraft share a callsign, prefer the one that is flying.
        const matches = planes.filter(
          (p) => p.callsign === callsign && p.latitude !== null && p.longitude !== null
        );
        const plane = matches.find((p) => !p.onGround) || matches[0];

        if (!plane) {
          setLive(null);
          setStatus("not-found");
          setPhase(decidePhase(null, seenRef.current, to));
          box = wholeRoute();
          return;
        }

        if (!plane.onGround && !trailRef.current.length && !seededRef.current && plane.icao24) {
          seededRef.current = true;
          const past = await fetchPastTrack(plane.icao24).catch(() => []);
          if (stopped) return;
          if (!trailRef.current.length) trailRef.current = past;
        }

        const sample = {
          lat: plane.latitude,
          lon: plane.longitude,
          heading: plane.heading || 0,
          onGround: plane.onGround,
          altitudeFt: plane.altitude === null ? null : Math.round(plane.altitude * 3.281),
          speedKmh: plane.velocity === null ? null : Math.round(plane.velocity * 3.6),
          updatedAt: new Date(),
        };
        const nextSeen = {
          ...sample,
          wasAirborne: Boolean(seenRef.current?.wasAirborne || !sample.onGround),
        };
        seenRef.current = nextSeen;
        saveSeen(tripId, nextSeen);

        if (!sample.onGround) {
          trailRef.current = addToTrail(trailRef.current, {
            lat: sample.lat,
            lon: sample.lon,
            altitudeFt: sample.altitudeFt,
            t: Date.now(),
          });
          saveTrail(tripId, trailRef.current);
          setTrail(trailRef.current);
        }

        setLive(sample);
        setSeen(nextSeen);
        setStatus("found");
        setPhase(decidePhase(sample, nextSeen, to));
        box = boxAround(plane.latitude, plane.longitude);
      } catch {
        if (!stopped) setStatus("error");
      }
    }

    check();
    const timer = setInterval(check, POLL_SECONDS * 1000);

    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [canSearch, tripId, flightNumber, from, to]);

  return canSearch
    ? { live, lastSeen: seen, status, phase, trail }
    : { live: null, lastSeen: seen, status: "idle", phase: decidePhase(null, seen, to), trail };
}
