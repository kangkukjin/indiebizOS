/* 원격런처와 회원 대화가 공유하는 답변 표시. 저장 원문은 바꾸지 않고
   파일을 읽는 권한과 방법은 각 화면이 제공한다. */
const chatMedia = (() => {
  function mapEnd(text, start) {
    // 마커 이름에 든 }], 따옴표와 중첩 배열까지 JSON 한 건의 끝을 찾는다.
    let depth = 0, quoted = false;
    for (let i = start; i < text.length; i++) {
      const c = text[i];
      if (quoted && c === '\\') { i++; continue; }
      if (c === '"') quoted = !quoted;
      if (quoted) continue;
      if (c === '{') depth++;
      if (c === '}' && --depth === 0) return text[i+1] === ']' ? i+2 : -1;
    }
    return -1;
  }

  function split(text) {
    const maps = [], images = new Map();
    let plain = '', last = 0, start = text.indexOf('[MAP:{');
    while (start >= 0) {
      const end = mapEnd(text,start+5);
      if (end < 0) break;
      try {
        const data = JSON.parse(text.slice(start+5,end-1));
        if (data.type === 'location_map' || data.type === 'route_map') {
          maps.push(data);
          plain += text.slice(last,start);
          last = end;
        }
      } catch { /* 일반 문장이나 미완성 태그는 그대로 둔다. */ }
      start = text.indexOf('[MAP:{',end);
    }
    // 같은 PNG를 미리보기와 큰 그림 링크로 두 번 적은 답변도 한 번만 표시한다.
    const local = /!?\[([^\]\n]*)\]\(<?([^<>\[\]\n]+?\.(?:png|jpe?g|webp|gif))>?\)/gi;
    function image(original, label, raw) {
      let path;
      try { path = decodeURIComponent(raw).replaceAll('\\','/').replace(/^(?:\.\/|~\/)/,''); }
      catch { return original; }
      if (/^(?:[a-z][a-z0-9+.-]+:|\/\/)/i.test(path) || /[\x00-\x1f?#]/.test(path)
          || path.split('/').includes('..')) return original;
      if (!images.has(path)) images.set(path, label || path.split('/').pop());
      return '';
    }
    plain = (plain + text.slice(last)).replace(local, image);
    // 파일 경로만 한 줄로 준 경우 (코드 표시 포함).
    plain = plain.replace(/^`?((?:\/|\.\/|~\/|outputs\/|captures\/|images\/|system_ai_images\/)[^`\n<>]*?\.(?:png|jpe?g|webp|gif))`?$/gim,
      (original,raw) => image(original,'',raw));
    return {text:maps.length || images.size ? plain.trim() : plain, maps, images};
  }

  function point(p) {
    const lat = Array.isArray(p) ? p[0] : p?.lat, lng = Array.isArray(p) ? p[1] : p?.lng;
    if (![lat,lng].every(v => typeof v === 'number' || (typeof v === 'string' && v.trim()))) return null;
    return Math.abs(lat) <= 90 && Math.abs(lng) <= 180 ? [+lat,+lng] : null;
  }

  let loading;
  function leaflet() {
    if (loading) return loading;
    if (window.L) return Promise.resolve(window.L);
    // 회원 페이지에서는 지도가 실제로 보일 때만 런처와 같은 판본을 읽는다.
    const base = 'https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.';
    const load = (tag, attrs, hash) => new Promise((resolve, reject) => {
      const el = Object.assign(document.createElement(tag), {crossOrigin:'anonymous',
        integrity:'sha256-' + hash, onload:resolve, onerror:reject}, attrs);
      document.head.append(el);
    });
    loading = Promise.all([
      load('link',{rel:'stylesheet',href:base+'css'},'p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY='),
      load('script',{src:base+'js'},'20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=')
    ]).then(() => window.L).catch(error => { loading = null; throw error; });
    return loading;
  }

  // 이력 교체 때 화면에서 빠진 지도는 이벤트와 타일을 함께 해제한다.
  class ChatMap extends HTMLElement {
    connectedCallback() {
      this.style.cssText = 'display:block;width:min(70vw,460px);max-width:100%;margin:10px 0;white-space:normal';
      const data = this.data;
      if (!data) return;
      const path = Array.isArray(data.path) ? data.path.map(point).filter(Boolean) : [];
      const pins = (data.type === 'route_map' ? [data.origin,data.destination] :
        Array.isArray(data.markers) ? data.markers : []).filter(p => point(p));
      if (!pins.length && point(data.center)) pins.push(data.center);
      const bounds = path.concat(pins.map(point));
      if (!bounds.length) { this.textContent = '지도에 표시할 좌표가 없습니다.'; return; }
      const area = document.createElement('div');
      area.style.cssText = 'height:clamp(230px,36vh,330px);border-radius:12px;isolation:isolate;background:#e9eee9';
      const caption = document.createElement('div');
      caption.style.cssText = 'font-size:0.8125rem;margin-top:5px;line-height:1.5';
      caption.textContent = data.type === 'route_map' ? pins.map(p => p.name).filter(Boolean).join(' → ') : data.title || '';
      this.replaceChildren(area,caption);
      this.visible = new IntersectionObserver(entries => {
        if (!entries.some(e => e.isIntersecting)) return;
        this.visible.disconnect();
        leaflet().then(L => {
          if (!this.contains(area) || !this.isConnected) return;
          const map = this.map = L.map(area,{scrollWheelZoom:false, dragging:!L.Browser.touch, trackResize:false});
          L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
            maxZoom:19, attribution:'© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>'
          }).addTo(map);
          if (path.length) L.polyline(path,{color:'#1666dc',weight:5}).addTo(map);
          pins.forEach((pin,i) => {
            const label = document.createElement('strong');
            label.textContent = pin.name || String(i+1);
            const marker = L.circleMarker(point(pin),{radius:9,color:'#fff',weight:2,
              fillColor:data.type === 'route_map' && !i ? '#147952' : '#bf3546',fillOpacity:1});
            marker.addTo(map).bindPopup(label);
          });
          map.fitBounds(bounds,{padding:[22,22],maxZoom:16});
          if (L.Browser.touch) {
            const pan = document.createElement('button');
            pan.type = 'button';
            pan.style.cssText = 'font:inherit;padding:4px 9px;margin-right:6px;background:#245644;color:white;border:0;border-radius:8px';
            pan.textContent = '지도 이동';
            pan.onclick = () => {
              if (map.dragging.enabled()) map.dragging.disable(); else map.dragging.enable();
              pan.textContent = map.dragging.enabled() ? '스크롤' : '지도 이동';
            };
            caption.prepend(pan);
          }
          this.resize = new ResizeObserver(() => map.invalidateSize());
          this.resize.observe(area);
        }).catch(() => {
          if (!this.contains(area)) return;
          area.style.height = 'auto';
          area.textContent = '지도를 불러오지 못했습니다.';
          for (const pin of pins) {
            const [lat,lng] = point(pin);
            const link = document.createElement('a');
            link.href = 'https://www.openstreetmap.org/?mlat='+lat+'&mlon='+lng+'#map=16/'+lat+'/'+lng;
            link.target = '_blank'; link.rel = 'noopener noreferrer';
            link.textContent = pin.name || lat+', '+lng;
            area.append(document.createElement('br'),link);
          }
        });
      });
      this.visible.observe(area);
    }

    disconnectedCallback() {
      this.visible?.disconnect();
      this.resize?.disconnect();
      this.map?.remove();
      this.map = null;
    }
  }
  customElements.define('ib-chat-map',ChatMap);

  class ChatImage extends HTMLElement {
    async connectedCallback() {
      const {path,label,source} = this;
      const img = document.createElement('img');
      img.alt = label;
      img.style.cssText = 'display:block;width:min(70vw,460px);max-width:100%;border-radius:10px;margin:8px 0;cursor:zoom-in';
      const link = document.createElement('a');
      link.target = '_blank'; link.rel = 'noopener noreferrer';
      link.append(img);
      this.replaceChildren(link);
      const failed = () => { link.replaceWith(document.createTextNode('이미지를 열 수 없습니다. ' + label)); };
      img.onerror = failed;
      try {
        const value = await source(path);
        if (!this.isConnected || !this.contains(img)) return;
        if (!value) { failed(); return; }
        if (value instanceof Blob) {
          const ext = path.split('.').pop().toLowerCase();
          const type = 'image/' + (ext === 'jpg' ? 'jpeg' : ext);
          this.url = URL.createObjectURL(value.slice(0,value.size,type));
        }
        link.href = img.src = this.url || value;
      } catch { failed(); }
    }

    disconnectedCallback() {
      if (this.url) URL.revokeObjectURL(this.url);
      this.url = null;
    }
  }
  customElements.define('ib-chat-image',ChatImage);

  function append(bubble, media, source) {
    for (const data of media.maps) {
      bubble.append(Object.assign(document.createElement('ib-chat-map'),{data}));
    }
    for (const [path,label] of media.images) {
      bubble.append(Object.assign(document.createElement('ib-chat-image'),{path,label,source}));
    }
  }
  return {split,append};
})();
