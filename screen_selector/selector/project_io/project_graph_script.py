"""Browser interaction for the derived project graph projection."""

from __future__ import annotations


def render_graph_script(payload: str) -> str:
    return _SCRIPT.replace("__PAYLOAD__", payload.replace("</", "<\\/"), 1)


_SCRIPT = r"""
let graph = __PAYLOAD__;
let labels = graph.labels;
const graphEl = document.getElementById('graph');
const graphSurface = document.getElementById('graphSurface');
let panState = null;
let scale = 1;
let horizontalAxis, verticalAxis;
let selectedNodeId = '';
let selectedEdgeId = '';
let frameMarkupIds = new Set();
let chosenIds = new Set();
let renderedViewport = '';
let viewportRenderPending = false;
let thumbnailEpoch = 0;
let thumbnailPending = false;
let thumbnailBridge = null;
let thumbnailViewport = '';
const thumbnails = new Map();
function resetGraphThumbnails() {
  thumbnailEpoch += 1;
  thumbnailPending = false;
  thumbnails.clear();
}
function resetPendingGraphThumbnailRequests() {
  thumbnailEpoch += 1;
  thumbnailPending = false;
  for (const [id, value] of thumbnails) if (value === 'pending') thumbnails.delete(id);
}
function invalidateGraphThumbnailNodes(ids) {
  if (!ids.length) return;
  for (const id of ids) thumbnails.delete(id);
  render();
}
function retryPendingGraphThumbnails() {
  let changed = false;
  for (const [id, value] of thumbnails) {
    if (value === 'pending') { thumbnails.delete(id); changed = true; }
  }
  if (changed) render();
}
function receiveGraphThumbnails(epoch, images) {
  if (epoch !== thumbnailEpoch || !graph.detailOptions.thumbnails) return;
  thumbnailPending = false;
  for (const [id, image] of Object.entries(images)) {
    thumbnails.delete(id);
    thumbnails.set(id, image);
    if (thumbnails.size > 192) thumbnails.delete(thumbnails.keys().next().value);
  }
  render();
}
function usesViewportRendering() { return graph.compact && graph.nodes.length > 200; }
function viewportKey() {
  const {left, top} = getGraphViewport();
  return [left, top, horizontalAxis.extent, verticalAxis.extent, scale].join(':');
}
function scheduleViewportRender() {
  if ((!usesViewportRendering() && !graph.detailOptions.thumbnails) || viewportRenderPending) return;
  viewportRenderPending = true;
  requestAnimationFrame(() => {
    viewportRenderPending = false;
    if (renderedViewport !== viewportKey()) render();
  });
}
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[ch]));
}
function splitGraphCurve(points, t) {
  const lerp = (a, b) => a.map((value, axis) => value + (b[axis] - value) * t);
  const a = lerp(points[0], points[1]), b = lerp(points[1], points[2]), c = lerp(points[2], points[3]);
  const d = lerp(a, b), e = lerp(b, c), f = lerp(d, e);
  return [[points[0], a, d, f], [f, e, c, points[3]]];
}
function clipGraphCurve(points, left, top, right, bottom) {
  // Hierarchy curves can span tens of thousands of rows. SVG clipping alone
  // still tessellates/rasterizes their complete strokes and markers. Subdivide
  // the exact cubic at viewport boundaries, retaining its actual visible arc.
  let start = 0, end = 1;
  for (const [axis, low, high] of [[0, left, right], [1, top, bottom]]) {
    const values = points.map(point => point[axis]);
    const increasing = values.every((value, index) => !index || value >= values[index-1]);
    const decreasing = values.every((value, index) => !index || value <= values[index-1]);
    if (!increasing && !decreasing) continue;
    if (Math.max(...values) < low || Math.min(...values) > high) return null;
    if (values[0] === values[3]) continue;
    const at = value => {
      if (increasing ? value <= values[0] : value >= values[0]) return 0;
      if (increasing ? value >= values[3] : value <= values[3]) return 1;
      let a = 0, b = 1;
      for (let i = 0; i < 24; i++) {
        const t = (a+b)/2, u = 1-t;
        const position = u*u*u*values[0] + 3*u*u*t*values[1] + 3*u*t*t*values[2] + t*t*t*values[3];
        if (increasing ? position < value : position > value) a=t; else b=t;
      }
      return (a+b)/2;
    };
    const a = at(low), b = at(high);
    start = Math.max(start, Math.min(a,b));
    end = Math.min(end, Math.max(a,b));
    if (start >= end) return null;
  }
  let clipped = end < 1 ? splitGraphCurve(points, end)[0] : points;
  if (start > 0) clipped = splitGraphCurve(clipped, start/end)[1];
  if (Math.max(...clipped.map(p => p[0])) < left || Math.min(...clipped.map(p => p[0])) > right) return null;
  return {points: clipped, endVisible: end === 1};
}
function render() {
  const currentViewport = viewportKey();
  if (graph.detailOptions.thumbnails && currentViewport !== thumbnailViewport) {
    thumbnailViewport = currentViewport;
    resetPendingGraphThumbnailRequests();
    if (thumbnailBridge) thumbnailBridge.cancel();
  }
  const {width, height} = graph;
  const nodeW = graph.nodeWidth;
  const nodeH = graph.nodeHeight;
  const edgeStartX = nodeW;
  const edgeY = nodeH / 2;
  const virtualized = usesViewportRendering();
  const details = !virtualized || scale >= 0.35;
  const viewport = getGraphViewport();
  const visibleLeft = viewport.left / scale;
  const visibleTop = viewport.top / scale;
  const visibleRight = (viewport.left + horizontalAxis.extent) / scale;
  const visibleBottom = (viewport.top + verticalAxis.extent) / scale;
  const overscan = 100 / scale;
  const left = visibleLeft - overscan;
  const top = visibleTop - overscan;
  const right = visibleRight + overscan;
  const bottom = visibleBottom + overscan;
  const inView = (x1, y1, x2, y2) => !virtualized || (x2 >= left && x1 <= right && y2 >= top && y1 <= bottom);
  const thumbnailRequests = [];
  let cachedVisibleThumbnails = 0;
  renderedViewport = viewportKey();
  const nodesById = new Map();
  for (const node of graph.nodes) {
    if (!nodesById.has(node.id)) nodesById.set(node.id, node);
  }
  let html = `<svg viewBox="0 0 ${width} ${height}">`;
  if (graph.compact) html += '<defs><marker id="edgeArrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto-start-reverse"><path class="edge-arrow" d="M 0 0 L 10 5 L 0 10 z"/></marker></defs>';
  for (const [edgeIndex, edge] of graph.edges.entries()) {
    const source = graph.positions[edge.source];
    const target = graph.positions[edge.target];
    if (!source || !target) continue;
    if (!inView(Math.min(source.x, target.x), Math.min(source.y, target.y),
                Math.max(source.x, target.x) + nodeW + 40, Math.max(source.y, target.y) + nodeH)) continue;
    const backwards = graph.compact && target.x < source.x;
    const startX = source.x + (backwards ? 0 : edgeStartX);
    const endX = target.x + (backwards ? edgeStartX : 0);
    const midX = graph.compact ? (startX + endX) / 2 : (source.x + target.x) / 2;
    const selectable = edge.id ? ' selectable' : '';
    const edgeId = edge.id ? ` data-id="${esc(edge.id)}"` : '';
    const points = graph.compact && edge.source === edge.target
      ? [[source.x + nodeW, source.y + edgeY], [source.x + nodeW + 48, source.y + edgeY - 36],
         [source.x + nodeW + 48, source.y + edgeY + 36], [source.x + nodeW, source.y + edgeY]]
      : graph.compact && source.x === target.x
      ? [[source.x + nodeW, source.y + edgeY], [source.x + nodeW + 40, source.y + edgeY],
         [target.x + nodeW + 40, target.y + edgeY], [target.x + nodeW, target.y + edgeY]]
      : [[startX, source.y + edgeY], [midX, source.y + edgeY], [midX, target.y + edgeY], [endX, target.y + edgeY]];
    const segment = virtualized ? clipGraphCurve(points, left, top, right, bottom) : {points, endVisible: true};
    if (!segment) continue;
    const p = segment.points;
    const path = `M${p[0][0]} ${p[0][1]} C${p[1][0]} ${p[1][1]}, ${p[2][0]} ${p[2][1]}, ${p[3][0]} ${p[3][1]}`;
    const arrow = graph.compact && segment.endVisible ? ' marker-end="url(#edgeArrow)"' : '';
    const sourceNode = nodesById.get(edge.source);
    const targetNode = nodesById.get(edge.target);
    const title = `${sourceNode?.label || edge.source} → ${targetNode?.label || edge.target}\n${labels[edge.kind] || edge.kind}`;
    html += `<path class="edge ${esc(edge.kind)}${selectable}" data-index="${edgeIndex}"${edgeId}${arrow} d="${path}"><title>${esc(title)}</title></path>`;
    if (graph.compact && edge.id) html += `<path class="edge-hit"${edgeId} d="${path}"><title>${esc(title)}</title></path>`;
  }
  for (const node of graph.nodes) {
    const pos = graph.positions[node.id];
    if (!inView(pos.x, pos.y, pos.x + nodeW, pos.y + nodeH)) continue;
    const classes = ['node', node.kind, node.status, nodeHidden(node) ? 'hidden' : ''].join(' ');
    const colorTag = (node.tags || []).find(tag => /^dataset_color=#[0-9a-f]{6}$/i.test(tag));
    const colorStyle = node.kind === 'dataset' && colorTag ? ` style="--dataset-color:${colorTag.split('=')[1]}"` : '';
    html += `<g class="${esc(classes)}" tabindex="0" role="button" aria-label="${esc(node.label)}" data-id="${esc(node.id)}"${colorStyle} transform="translate(${pos.x}, ${pos.y})">`;
    html += `<title>${esc(node.label)}\n${esc(node.path)}\n${esc(node.detail)}\n${esc(node.description || '')}</title>`;
    html += `<rect width="${nodeW}" height="${nodeH}"></rect>`;
    if (details) {
    const labelWidth = nodeW - graph.labelX - (graph.showVisibilityControls && node.kind !== 'dataset' ? graph.visibilityButtonSize + 12 : 8);
    const label = graph.compact ? elide(node.label, labelWidth, graph.labelFontSize) : String(node.label).slice(0, graph.labelLimit);
    html += `<text x="${graph.labelX}" y="${graph.labelY}" style="font-size:${graph.labelFontSize}px">${esc(label)}</text>`;
    const subtitle = graph.compact ? elide(node.subtitle, nodeW - graph.labelX - 8, graph.subtitleFontSize) : node.subtitle;
    html += `<text x="${graph.labelX}" y="${graph.subtitleY}" style="font-size:${graph.subtitleFontSize}px">${esc(subtitle)}</text>`;
    let detailY = 44;
    const options = graph.detailOptions;
    if (options.thumbnails && node.kind !== 'dataset') {
      const image = thumbnails.get(node.id);
      if (image && image !== 'pending') {
        html += `<image class="node-thumbnail" x="8" y="${detailY}" width="${nodeW - 16}" height="70" preserveAspectRatio="xMidYMid meet" href="${esc(image)}"/>`;
      } else {
        const message = image === 'pending' ? labels.thumbnail_loading : thumbnails.has(node.id) ? labels.thumbnail_unavailable :
          (thumbnails.size >= 192 ? labels.thumbnail_zoom : labels.thumbnail_loading);
        html += `<text class="thumbnail-status" x="8" y="${detailY + 38}" style="font-size:10px">${esc(elide(message, nodeW - 16, 10))}</text>`;
      }
      if (scale >= 0.35 &&
          pos.x + nodeW >= visibleLeft && pos.x <= visibleRight &&
          pos.y + nodeH >= visibleTop && pos.y <= visibleBottom) {
        if (thumbnails.has(node.id)) {
          cachedVisibleThumbnails++;
          // Keep the visible cache entries newest so an offscreen entry is
          // evicted first when scrolling. Never churn a viewport over budget.
          thumbnails.delete(node.id);
          thumbnails.set(node.id, image);
        } else thumbnailRequests.push(node.id);
      }
    }
    if (options.thumbnails) detailY += 78;
    if (options.entity_type) {
      if (node.entityType) html += `<text class="node-entity-type" x="8" y="${detailY + 9}" style="font-size:10px">${esc(elide(node.entityType, nodeW - 16, 10))}</text>`;
      detailY += 16;
    }
    if (options.coordinates) {
      if (node.coordinates) html += `<text class="node-coordinates" x="8" y="${detailY + 9}" style="font-size:10px">${esc(elide(node.coordinates, nodeW - 16, 10))}</text>`;
      detailY += 16;
    }
    if (options.description && node.description) {
      const lines = wrapDescription(node.description, nodeW - 16);
      lines.forEach((line, index) => {
        html += `<text class="node-description" x="8" y="${detailY + 9 + 13 * index}" style="font-size:10px">${esc(line)}</text>`;
      });
    }
    if (graph.showVisibilityControls && node.kind !== 'dataset') {
      const hidden = node.status === 'hidden' || (node.tags || []).includes('hidden');
      const feature = node.kind.startsWith('feature_');
      const visibilityLabel = hidden ? (feature ? labels.show_feature : labels.show_tree) : (feature ? labels.hide_feature : labels.hide_tree);
      const cx = nodeW - graph.visibilityButtonSize - 4;
      const cy = 4;
      const slash = hidden ? `<path d="M4 ${graph.visibilityButtonSize - 4} L${graph.visibilityButtonSize - 4} 4"></path>` : '';
      html += `<g class="visibility-control" tabindex="0" role="button" aria-label="${esc(visibilityLabel)}" data-id="${esc(node.id)}" transform="translate(${cx}, ${cy})"><title>${esc(visibilityLabel)}</title>`;
      html += `<rect width="${graph.visibilityButtonSize}" height="${graph.visibilityButtonSize}" rx="3"></rect>`;
      html += `<path d="M3 ${graph.visibilityButtonSize / 2} C6 4, ${graph.visibilityButtonSize - 6} 4, ${graph.visibilityButtonSize - 3} ${graph.visibilityButtonSize / 2} C${graph.visibilityButtonSize - 6} ${graph.visibilityButtonSize - 4}, 6 ${graph.visibilityButtonSize - 4}, 3 ${graph.visibilityButtonSize / 2}"></path>`;
      html += `<path d="M${graph.visibilityButtonSize / 2 - 2} ${graph.visibilityButtonSize / 2} A2 2 0 1 0 ${graph.visibilityButtonSize / 2 + 2} ${graph.visibilityButtonSize / 2} A2 2 0 1 0 ${graph.visibilityButtonSize / 2 - 2} ${graph.visibilityButtonSize / 2}"></path>`;
      html += slash;
      html += `</g>`;
    }
    }
    html += `</g>`;
  }
  html += '</svg>';
  graphSurface.innerHTML = html;
  positionSvg();
  for (const item of graphEl.querySelectorAll('.node')) {
    item.addEventListener('click', event => {
      if (event.ctrlKey || event.shiftKey) {
        nodeAction(event.ctrlKey ? 'toggle' : 'add', item.dataset.id);
        return;
      }
      selectNode(item.dataset.id);
      selectEdge('');
      const node = graph.nodes.find(candidate => candidate.id === item.dataset.id);
      if (node) nodeAction('select', node.id);
    });
    item.addEventListener('keydown', event => {
      if (event.target !== item || !['Enter', ' '].includes(event.key)) return;
      event.preventDefault();
      item.dispatchEvent(new MouseEvent('click', {
        bubbles: true, ctrlKey: event.ctrlKey, shiftKey: event.shiftKey}));
    });
    item.addEventListener('contextmenu', () => nodeAction('menu', item.dataset.id));
  }
  for (const item of graphEl.querySelectorAll('.visibility-control')) {
    item.addEventListener('click', event => {
      event.stopPropagation();
      if (item.dataset.id) nodeAction('visibility', item.dataset.id);
    });
    item.addEventListener('keydown', event => {
      if (!['Enter', ' '].includes(event.key)) return;
      event.preventDefault();
      event.stopPropagation();
      item.dispatchEvent(new MouseEvent('click', {bubbles: true}));
    });
  }
  for (const item of graphEl.querySelectorAll('.edge.selectable, .edge-hit')) {
    item.addEventListener('click', event => {
      event.stopPropagation();
      selectEdge(item.dataset.id);
      selectNode('');
      if (item.dataset.id) {
        window.location.href = `screph-edge://select/${encodeURIComponent(item.dataset.id)}`;
      }
    });
    item.addEventListener('contextmenu', () => {
      if (item.dataset.id) window.location.href = `screph-edge://menu/${encodeURIComponent(item.dataset.id)}`;
    });
  }
  selectNode(selectedNodeId);
  selectEdge(selectedEdgeId);
  applyNodeMarks();
  const thumbnailCapacity = Math.max(0, 192 - cachedVisibleThumbnails);
  if (thumbnailBridge && thumbnailRequests.length && thumbnailCapacity && !thumbnailPending) {
    const selectedIndex = thumbnailRequests.indexOf(selectedNodeId);
    if (selectedIndex > 0) thumbnailRequests.unshift(thumbnailRequests.splice(selectedIndex, 1)[0]);
    thumbnailPending = true;
    const request = {epoch: thumbnailEpoch, ids: thumbnailRequests.slice(0, Math.min(24, thumbnailCapacity))};
    setTimeout(() => {
      if (request.epoch === thumbnailEpoch && graph.detailOptions.thumbnails)
        thumbnailBridge.request(JSON.stringify(request));
    }, 0);
  }
}
const measureContext = document.createElement('canvas').getContext('2d');
const elisionCache = new Map();
function elide(text, width, fontSize) {
  let value = String(text ?? '');
  const key = JSON.stringify([value, width, fontSize]);
  if (elisionCache.has(key)) return elisionCache.get(key);
  measureContext.font = `${fontSize}px Segoe UI, sans-serif`;
  if (measureContext.measureText(value).width > width) {
    while (value && measureContext.measureText(value + '…').width > width) value = value.slice(0, -1);
    value += '…';
  }
  if (elisionCache.size >= 4096) elisionCache.clear();
  elisionCache.set(key, value);
  return value;
}
function wrapDescription(text, width) {
  const value = String(text).replace(/\s+/g, ' ').trim().slice(0, 512);
  measureContext.font = '10px Segoe UI, sans-serif';
  let end = value.length;
  while (end > 0 && measureContext.measureText(value.slice(0, end)).width > width) end--;
  if (end === value.length) return [value];
  const space = value.lastIndexOf(' ', end);
  if (space > 0) end = space;
  return [value.slice(0, end), elide(value.slice(end).trim(), width, 10)];
}
function getGraphViewport() {
  return {left: graphEl.scrollLeft - horizontalAxis.origin,
          top: graphEl.scrollTop - verticalAxis.origin, scale};
}
function setGraphViewport(left, top) {
  graphEl.scrollLeft = horizontalAxis.origin + left;
  graphEl.scrollTop = verticalAxis.origin + top;
  scheduleViewportRender();
}
// Match the Canvas pasteboard on each axis. The scroll surface offsets the
// SVG origin so native nonnegative scroll values can represent negative offsets.
function graphAxis(length, extent) {
  const margin = Math.floor(extent / 4);
  const pixels = Math.round(length);
  if (pixels >= extent) return {length, extent, origin: margin, surface: pixels + 2 * margin};
  const hidden = Math.min(margin, Math.floor(pixels * 0.75));
  return {length, extent, origin: extent - pixels + hidden, surface: 2 * extent - pixels + 2 * hidden};
}
function positionSvg() {
  const svg = graphSurface.firstElementChild;
  if (!svg) return;
  svg.style.left = `${horizontalAxis.origin}px`;
  svg.style.top = `${verticalAxis.origin}px`;
  svg.setAttribute('width', horizontalAxis.length);
  svg.setAttribute('height', verticalAxis.length);
}
function layoutGraphSurface() {
  horizontalAxis = graphAxis(graph.width * scale, graphEl.clientWidth);
  verticalAxis = graphAxis(graph.height * scale, graphEl.clientHeight);
  graphSurface.style.width = `${horizontalAxis.surface}px`;
  graphSurface.style.height = `${verticalAxis.surface}px`;
  positionSvg();
}
function restoreGraphViewport(viewport) {
  scale = Math.min(2.5, Math.max(0.02, Number(viewport?.scale) || 1));
  layoutGraphSurface();
  setGraphViewport(Number(viewport?.left) || 0, Number(viewport?.top) || 0);
}
function edgePull(start, end, extent, pointer) {
  const margin = extent / 4;
  if (margin <= 0 || pointer < 0 || pointer > extent) return 0;
  const pull = (closeness, distance) =>
    closeness ** 2 * Math.min(1, Math.max(0, 2 - distance / extent)) * distance;
  if (pointer < margin && start < margin) return pull(1 - pointer / margin, margin - start);
  if (pointer > extent - margin && end > extent - margin)
    return -pull((pointer - (extent - margin)) / margin, end - (extent - margin));
  return 0;
}
function zoomAxis(axis, offset, pointer, ratio) {
  const anchor = Math.min(axis.length, Math.max(0, offset + pointer));
  const target = offset + anchor * (ratio - 1);
  return target - edgePull(-target, axis.length * ratio - target, axis.extent, pointer);
}
function zoomGraph(factor, x = graphEl.clientWidth / 2, y = graphEl.clientHeight / 2) {
  if (!Number.isFinite(factor) || factor <= 0) return;
  const viewport = getGraphViewport();
  const nextScale = Math.min(2.5, Math.max(0.02, scale * factor));
  if (nextScale === scale) return;
  const ratio = nextScale / scale;
  const left = zoomAxis(horizontalAxis, viewport.left, x, ratio);
  const top = zoomAxis(verticalAxis, viewport.top, y, ratio);
  scale = nextScale;
  layoutGraphSurface();
  setGraphViewport(left, top);
}
function graphAxisCentre(axis) {
  return (axis.length - axis.extent) / 2;
}
function placeNewGraph() {
  layoutGraphSurface();
  setGraphViewport(Math.min(0, graphAxisCentre(horizontalAxis)),
                   Math.min(0, graphAxisCentre(verticalAxis)));
}
function fitGraph() {
  scale = Math.min(1, Math.max(0.02, Math.min(graphEl.clientWidth / graph.width, graphEl.clientHeight / graph.height)));
  layoutGraphSurface();
  setGraphViewport(graphAxisCentre(horizontalAxis), graphAxisCentre(verticalAxis));
}
function focusGraphSelection() {
  const position = graph.positions[selectedNodeId];
  let x, y;
  if (position) {
    x = position.x + graph.nodeWidth / 2;
    y = position.y + graph.nodeHeight / 2;
  } else {
    const edge = graph.edges.find(item => item.id === selectedEdgeId);
    const source = edge && graph.positions[edge.source];
    const target = edge && graph.positions[edge.target];
    if (!source || !target) return;
    x = (source.x + target.x + graph.nodeWidth) / 2;
    y = (source.y + target.y + graph.nodeHeight) / 2;
  }
  if (scale < 0.8) { scale = 1; layoutGraphSurface(); }
  setGraphViewport(x * scale - horizontalAxis.extent / 2, y * scale - verticalAxis.extent / 2);
}
function updateGraph(payload) {
  const viewport = graph.nodes.length ? getGraphViewport() : null;
  const oldKeys = new Map(graph.nodes.map(node => [node.id, node.thumbnailKey]));
  const newKeys = new Map(payload.nodes.map(node => [node.id, node.thumbnailKey]));
  // Cancel only pending deliveries. Stable crops survive presentation changes;
  // authored shape/point/source changes invalidate their own node.
  thumbnailEpoch += 1;
  thumbnailPending = false;
  for (const [id, value] of thumbnails) {
    if (value === 'pending' || !newKeys.has(id) || newKeys.get(id) !== oldKeys.get(id))
      thumbnails.delete(id);
  }
  graph = payload;
  labels = graph.labels;
  if (viewport) restoreGraphViewport(viewport);
  else placeNewGraph();
  render();
  selectNode(selectedNodeId);
  selectEdge(selectedEdgeId);
}
graphEl.addEventListener('wheel', event => {
  if (!event.deltaY) return;
  event.preventDefault();
  const rect = graphEl.getBoundingClientRect();
  zoomGraph(event.deltaY < 0 ? 1.2 : 1 / 1.2,
    event.clientX - rect.left, event.clientY - rect.top);
}, {passive: false});
function nodeHidden(node) {
  return node.status === 'hidden' || (node.tags || []).includes('hidden');
}
function nodeAction(action, nodeId) {
  window.location.href = `screph-node://${action}/${encodeURIComponent(nodeId)}`;
}
// The menu of an object is the one of the tree, the page has none of its own.
document.addEventListener('contextmenu', event => event.preventDefault());
graphEl.addEventListener('pointerdown', event => {
  if (!event.isPrimary || event.button !== 0 || event.target.closest('.node, .edge.selectable, .edge-hit, .visibility-control')) return;
  panState = {
    pointerId: event.pointerId,
    dragging: false,
    x: event.clientX,
    y: event.clientY,
    left: graphEl.scrollLeft,
    top: graphEl.scrollTop
  };
  graphEl.setPointerCapture(event.pointerId);
  event.preventDefault();
});
graphEl.addEventListener('pointermove', event => {
  if (!panState || event.pointerId !== panState.pointerId) return;
  if (!(event.buttons & 1)) { finishGraphPan(); return; }
  if (!panState.dragging) {
    if (Math.hypot(event.clientX - panState.x, event.clientY - panState.y) < 4) return;
    panState.dragging = true;
    graphEl.classList.add('panning');
  }
  graphEl.scrollLeft = panState.left - (event.clientX - panState.x);
  graphEl.scrollTop = panState.top - (event.clientY - panState.y);
});
function finishGraphPan(event) {
  if (event && panState && event.pointerId !== panState.pointerId) return;
  if (!panState) return;
  const pointerId = panState.pointerId;
  panState = null;
  graphEl.classList.remove('panning');
  if (graphEl.hasPointerCapture(pointerId)) graphEl.releasePointerCapture(pointerId);
}
graphEl.addEventListener('pointerup', finishGraphPan);
graphEl.addEventListener('pointercancel', finishGraphPan);
graphEl.addEventListener('lostpointercapture', finishGraphPan);
window.addEventListener('blur', () => finishGraphPan());
function selectNode(nodeId) {
  const normalized = String(nodeId ?? '');
  selectedNodeId = normalized;
  for (const old of graphEl.querySelectorAll('.selected')) old.classList.remove('selected');
  highlightGraphContext();
  if (!normalized) {
    return;
  }
  const item = Array.from(graphEl.querySelectorAll('.node'))
    .find(candidate => candidate.dataset.id === normalized);
  if (!item) return;
  item.classList.add('selected');
}
function applyNodeMarks() {
  for (const node of graphEl.querySelectorAll('.node')) {
    node.classList.toggle('frame-markup', frameMarkupIds.has(node.dataset.id));
    node.classList.toggle('chosen', chosenIds.has(node.dataset.id));
  }
}
function setFrameMarkupNodes(ids) {
  // A view aid for the current timeline frame; selection stays unchanged.
  frameMarkupIds = new Set((ids || []).map(id => String(id)));
  applyNodeMarks();
}
function setChosenNodes(ids) {
  // The shared set of Ctrl and Shift, the same as in the tree and on Canvas.
  chosenIds = new Set(ids);
  applyNodeMarks();
}
function selectEdge(edgeId) {
  const normalized = String(edgeId ?? '');
  selectedEdgeId = normalized;
  for (const old of graphEl.querySelectorAll('.selected-edge')) {
    old.classList.remove('selected-edge');
  }
  highlightGraphContext();
  if (!normalized) return;
  const item = Array.from(graphEl.querySelectorAll('.edge.selectable'))
    .find(candidate => candidate.dataset.id === normalized);
  if (item) item.classList.add('selected-edge');
}
function highlightGraphContext() {
  if (!graph.compact) return;
  const related = new Set();
  const path = new Set();
  if (graph.positions[selectedNodeId]) {
    related.add(selectedNodeId);
    let id = selectedNodeId;
    while (id && !path.has(id)) {
      path.add(id);
      related.add(id);
      id = graph.layoutParents[id];
    }
  }
  const edges = new Set();
  graph.edges.forEach((edge, index) => {
    if ((selectedEdgeId && edge.id === selectedEdgeId) ||
        (selectedNodeId && (edge.source === selectedNodeId || edge.target === selectedNodeId)) ||
        (path.has(edge.source) && path.has(edge.target) && graph.layoutParents[edge.target] === edge.source)) {
      edges.add(index);
      related.add(edge.source);
      related.add(edge.target);
    }
  });
  for (const node of graphEl.querySelectorAll('.node')) {
    const active = related.has(node.dataset.id);
    node.classList.toggle('related-node', active);
    node.classList.toggle('graph-muted', related.size > 0 && !active);
  }
  for (const edge of graphEl.querySelectorAll('.edge')) {
    const active = edges.has(Number(edge.dataset.index));
    edge.classList.toggle('related-edge', active);
    edge.classList.toggle('graph-muted', related.size > 0 && !active);
  }
}
placeNewGraph();
if (typeof QWebChannel === 'function' && typeof qt !== 'undefined') {
  new QWebChannel(qt.webChannelTransport, channel => {
    thumbnailBridge = channel.objects.graphThumbnails;
    render();
  });
}
render();
graphEl.addEventListener('scroll', scheduleViewportRender, {passive: true});
new ResizeObserver(() => {
  const {left, top} = getGraphViewport();
  const oldWidth = horizontalAxis.extent, oldHeight = verticalAxis.extent;
  if (oldWidth === graphEl.clientWidth && oldHeight === graphEl.clientHeight) return;
  layoutGraphSurface();
  setGraphViewport(left + (oldWidth - horizontalAxis.extent) / 2,
                   top + (oldHeight - verticalAxis.extent) / 2);
}).observe(graphEl);
"""
