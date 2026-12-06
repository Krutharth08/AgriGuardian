// Leaflet maps for store/operator locations and the mission view (§F.3).
// Leaflet 1.9.4 is vendored in ../vendor/leaflet and loaded as a classic script (window.L).
// OSM tile policy: no prefetching, no bulk download, no offline caching.
import { cellStyle, probabilityColor } from './logic.js';
import { el, t } from './dom.js';

export const DEFAULT_TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
const DEFAULT_ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>';
const INDIA_CENTER = [22.5, 79.0];

/** Tile settings from config.js (tileUrl, tileAttribution); OSM is the default. */
export function tileSettings(config = window.AGRIGUARDIAN_CONFIG || {}) {
  return {
    url: typeof config.tileUrl === 'string' && config.tileUrl ? config.tileUrl : DEFAULT_TILE_URL,
    attribution: typeof config.tileAttribution === 'string' && config.tileAttribution ? config.tileAttribution : DEFAULT_ATTRIBUTION,
    maxZoom: 19,
  };
}

/** Create a map inside container, or show an honest message and return null if Leaflet did not load. */
export function createBaseMap(container, { center = INDIA_CENTER, zoom = 5 } = {}) {
  const L = window.L;
  container.classList.add('drone-map');
  if (!L) { container.replaceChildren(el('p', { class: 'form-message', text: t('map_unavailable') })); return null; }
  let map;
  try {
    map = L.map(container, { maxZoom: 19, scrollWheelZoom: false, tap: true }).setView(center, zoom);
    const tiles = tileSettings();
    L.tileLayer(tiles.url, { maxZoom: tiles.maxZoom, attribution: tiles.attribution }).addTo(map);
  } catch (error) {
    container.replaceChildren(el('p', { class: 'form-message', text: t('map_unavailable') }));
    return null;
  }
  // The container may have been attached after creation; recompute the size once it is in the document.
  setTimeout(() => map.invalidateSize(), 50);
  return map;
}

/** A map where clicking or dragging sets a single point. onChange({lat, lon}) receives 6-decimal values. */
export function createLocationPicker(container, { lat = null, lon = null, onChange } = {}) {
  const hasPoint = Number.isFinite(lat) && Number.isFinite(lon);
  const map = createBaseMap(container, hasPoint ? { center: [lat, lon], zoom: 13 } : {});
  if (!map) return { set() {}, map: null };
  const L = window.L;
  let marker = null;
  const round = value => Math.round(value * 1e6) / 1e6;
  const place = (newLat, newLon, notify = true) => {
    if (!marker) {
      marker = L.marker([newLat, newLon], { draggable: true, keyboard: true, title: t('map_location_marker') }).addTo(map);
      marker.on('dragend', () => { const point = marker.getLatLng(); onChange?.({ lat: round(point.lat), lon: round(point.lng) }); });
    } else marker.setLatLng([newLat, newLon]);
    if (notify) onChange?.({ lat: round(newLat), lon: round(newLon) });
  };
  if (hasPoint) place(lat, lon, false);
  map.on('click', event => place(event.latlng.lat, event.latlng.lng));
  return {
    map,
    set(newLat, newLon) {
      if (!Number.isFinite(newLat) || !Number.isFinite(newLon)) return;
      place(newLat, newLon, false);
      map.setView([newLat, newLon], Math.max(map.getZoom(), 13));
    },
  };
}

function textTooltip(text) {
  return el('span', { text });
}

/**
 * Draw the mission layers. Every argument is GeoJSON from the API (or null).
 * Returns the Leaflet bounds of what was drawn, so the caller can fit the view.
 */
export function drawMission(map, layers) {
  try { return drawMissionLayers(map, layers); }
  catch (error) { console.warn('Mission layers could not be drawn:', error); map.getContainer().after(el('p', { class: 'form-message', text: t('map_layers_failed') })); return null; }
}

function drawMissionLayers(map, { boundary, geofence, path, spraySegments }) {
  const L = window.L;
  const group = L.featureGroup().addTo(map);
  if (geofence) L.geoJSON(geofence, { style: { color: '#7a3db8', weight: 2, dashArray: '6 4', fill: false }, interactive: false }).addTo(group);
  if (boundary) L.geoJSON(boundary, { style: { color: '#193d2b', weight: 2, fillColor: '#5a8b57', fillOpacity: 0.08 }, interactive: false }).addTo(group);
  if (path) L.geoJSON(path, { style: { color: '#2d3a33', weight: 1.5, opacity: 0.8, dashArray: '2 4' }, interactive: false }).addTo(group);
  if (spraySegments) L.geoJSON(spraySegments, { style: { color: '#0b7fa8', weight: 5, opacity: 0.85 }, interactive: false }).addTo(group);
  const bounds = group.getBounds();
  if (bounds.isValid()) map.fitBounds(bounds, { padding: [16, 16] });
  return group;
}

/**
 * Draw spot-map cells coloured by probability. When selectable, clicking a cell calls onToggle(cellId).
 * Returns { update(selection) } to restyle after the selection changes.
 */
export function drawCells(map, cells, options = {}) {
  try { return drawCellLayers(map, cells, options); }
  catch (error) { console.warn('Spot-map cells could not be drawn:', error); map.getContainer().after(el('p', { class: 'form-message', text: t('map_layers_failed') })); return null; }
}

function drawCellLayers(map, cells, { selection = [], selectable = false, onToggle } = {}) {
  const L = window.L;
  const layers = new Map();
  const group = L.featureGroup().addTo(map);
  for (const cell of cells || []) {
    if (!cell || !cell.polygon || typeof cell.id !== 'string') continue;
    const layer = L.geoJSON(cell.polygon, { style: () => cellStyle(cell, { selected: selection.includes(cell.id) }), bubblingMouseEvents: false });
    const score = typeof cell.score === 'number' && Number.isFinite(cell.score) ? cell.score.toFixed(2) : t('cell_no_score');
    layer.bindTooltip(textTooltip(t('cell_tooltip', { id: cell.id, score, images: cell.n_images ?? 0 }) + (cell.flagged ? ` · ${t('cell_flagged')}` : '')), { sticky: true });
    if (selectable) layer.on('click', () => onToggle?.(cell.id));
    layer.addTo(group);
    layers.set(cell.id, { layer, cell });
  }
  return {
    group,
    update(newSelection) {
      for (const { layer, cell } of layers.values()) layer.setStyle(cellStyle(cell, { selected: newSelection.includes(cell.id) }));
    },
  };
}

/** Legend for the mission map (static text, no server data). */
export function mapLegend({ cells = false } = {}) {
  const item = (swatchStyle, label) => el('span', { class: 'drone-legend-item' }, el('i', { attrs: { style: swatchStyle, 'aria-hidden': 'true' } }), label);
  const legend = el('div', { class: 'drone-legend' },
    item('border:2px solid #193d2b;background:rgba(90,139,87,.15)', t('legend_field')),
    item('border:2px dashed #7a3db8', t('legend_geofence')),
    item('border-top:2px dashed #2d3a33', t('legend_path')),
    item('background:#0b7fa8', t('legend_spray')));
  if (cells) {
    legend.append(
      item(`background:${probabilityColor(0)}`, t('legend_low')),
      item(`background:${probabilityColor(0.5)}`, t('legend_mid')),
      item(`background:${probabilityColor(1)}`, t('legend_high')),
      item('border:1px dashed #7b8580', t('legend_no_data')),
      item('border:3px solid #1f5fbf', t('legend_selected')));
  }
  return legend;
}
