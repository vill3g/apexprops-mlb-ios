/* ShadowTrade 3D WebGL Trading Floor (BTC, OKX FLOW, SHADOW_AI & KALSHI MM) */
(function () {
  const AGENTS = [
    { name: 'BTC', role: 'Bitcoin 15m', title: '₿ BTC', color: 0xf59e0b, hex: '#f59e0b', jacket: 0xb45309 },
    { name: 'ETH', role: 'Ethereum 15m', title: 'Ξ ETH', color: 0x818cf8, hex: '#818cf8', jacket: 0x4f46e5 },
    { name: 'OKX', role: 'Perp Flow', title: '📊 OKX FLOW', color: 0x22d3ee, hex: '#22d3ee', jacket: 0x0e7490 },
    { name: 'SHADOW_AI', role: 'Lead Trader', title: '🧠 SHADOW_AI', color: 0x34d399, hex: '#34d399', jacket: 0x047857 },
    { name: 'KALSHI MM', role: 'Market Maker', title: '🏛 KALSHI MM', color: 0xf472b6, hex: '#f472b6', jacket: 0xbe185d }
  ];

  const animatedTradeIds = new Set();
  const state = { chop: false, bias: 'NEUTRAL', running: true };
  let renderer, scene, camera, canvas;
  let desks3D = [], screenCanvases = [], deskLights = [];
  let activeOrbs = [], ambientPulses = [], shockwaves = [], sparks3D = [], floatLabels = [];
  let ledCanvas, ledCtx, ledTex, animId = null, clock = null, screenTick = 0;

  function makeLabelSprite(text, colorHex) {
    const c = document.createElement('canvas');
    c.width = 256; c.height = 64;
    const cx = c.getContext('2d');
    cx.fillStyle = 'rgba(6,10,20,0.88)';
    cx.strokeStyle = colorHex;
    cx.lineWidth = 4;
    cx.beginPath(); cx.roundRect(6, 8, 244, 48, 12); cx.fill(); cx.stroke();
    cx.fillStyle = colorHex;
    cx.font = 'bold 26px monospace';
    cx.textAlign = 'center'; cx.textBaseline = 'middle';
    cx.fillText(text, 128, 33);
    const tex = new THREE.CanvasTexture(c);
    const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, opacity: 1.0 });
    const sp = new THREE.Sprite(mat);
    sp.scale.set(1.85, 0.46, 1);
    return sp;
  }

  function makeMonitorScreen(idx, accentHex) {
    const sc = document.createElement('canvas');
    sc.width = 256; sc.height = 96;
    const sctx = sc.getContext('2d');
    const tex = new THREE.CanvasTexture(sc);
    tex.minFilter = THREE.LinearFilter;
    const pts = Array.from({ length: 24 }, (_, k) => 48 + Math.sin(k * 0.5 + idx) * 16);
    return { sc, sctx, tex, pts, accentHex, idx };
  }

  function resize3D() {
    if (!canvas || !renderer || !camera) return;
    const parent = canvas.parentElement;
    const r = parent ? parent.getBoundingClientRect() : canvas.getBoundingClientRect();
    const w = Math.max(100, r.width || 360);
    const h = Math.max(60, r.height || 75);
    renderer.setSize(w, h, false);
    const aspect = w / h;
    camera.aspect = aspect;
    // Tight close-up framing so the 5 traders & desks fill the strip edge-to-edge on mobile & desktop
    camera.fov = aspect > 8 ? 22 : (aspect > 4.5 ? 26 : 30);
    camera.position.z = aspect > 8 ? 8.2 : (aspect > 4.5 ? 6.6 : 6.0);
    camera.updateProjectionMatrix();
  }

  function spawnOrderTicket(hexColor, blocked, labelText) {
    if (!scene) return;
    const cssCol = '#' + hexColor.toString(16).padStart(6, '0');
    const ticket = makeLabelSprite(labelText || (blocked ? 'BLOCKED' : 'ORDER'), cssCol);
    scene.add(ticket);
    const trail = [];
    for (let tIdx = 0; tIdx < 7; tIdx++) {
      const tm = new THREE.Mesh(
        new THREE.SphereGeometry(0.11 - tIdx * 0.012, 10, 10),
        new THREE.MeshBasicMaterial({ color: hexColor, transparent: true, opacity: 0.85 - tIdx * 0.11 })
      );
      scene.add(tm);
      trail.push(tm);
    }
    const orderLight = new THREE.PointLight(hexColor, 2.6, 5.5);
    scene.add(orderLight);
    activeOrbs.push({
      mesh: ticket, trail, light: orderLight,
      p: 0, blocked, hexColor, cssCol,
      startX: -0.8, startZ: 0.15,
      endX: blocked ? 2.2 : 5.4, endZ: -0.35,
      impacted: false
    });
    const lead = desks3D[3];
    if (lead && !blocked) {
      lead.mode = 'WALKING';
      lead.targetX = 3.2;
      lead.targetZ = 0.2;
      lead.huddleTimer = 1.4;
    }
  }

  function init3DFloor() {
    if (typeof THREE === 'undefined') {
      setTimeout(init3DFloor, 250);
      return;
    }
    const oldCanvas = document.getElementById('cryptoFloorCanvas');
    if (!oldCanvas) return;

    // Replace existing 2D canvas cleanly so WebGL context initializes fresh
    const freshCanvas = document.createElement('canvas');
    freshCanvas.id = 'cryptoFloorCanvas';
    freshCanvas.className = oldCanvas.className || 'w-full h-full block cursor-pointer p-0 m-0';
    oldCanvas.parentNode.replaceChild(freshCanvas, oldCanvas);
    canvas = freshCanvas;

    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.48;

    scene = new THREE.Scene();
    scene.background = new THREE.Color(0x080f1e);
    scene.fog = new THREE.FogExp2(0x080f1e, 0.022);

    camera = new THREE.PerspectiveCamera(32, 1, 0.1, 100);
    camera.position.set(0, 3.8, 13.5);
    camera.lookAt(-0.4, 0.9, 0);

    // Studio Lighting
    scene.add(new THREE.HemisphereLight(0xf1f5f9, 0x334155, 1.55));
    scene.add(new THREE.AmbientLight(0x94a3b8, 0.9));
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.85);
    keyLight.position.set(2, 9, 10);
    scene.add(keyLight);
    const rimLight = new THREE.DirectionalLight(0x67e8f9, 1.1);
    rimLight.position.set(-6, 6, -6);
    scene.add(rimLight);
    const leftSoftbox = new THREE.PointLight(0xe2e8f0, 2.4, 14);
    leftSoftbox.position.set(-4.2, 4.4, -0.2);
    scene.add(leftSoftbox);
    const rightSoftbox = new THREE.PointLight(0xfce7f3, 2.2, 12);
    rightSoftbox.position.set(6.4, 4.4, -0.2);
    scene.add(rightSoftbox);

    // Slate Tile Floor + Glowing Zones + Runway
    const fCanvas = document.createElement('canvas');
    fCanvas.width = 512; fCanvas.height = 512;
    const fCtx = fCanvas.getContext('2d');
    fCtx.fillStyle = '#090f1d'; fCtx.fillRect(0, 0, 512, 512);
    for (let gx = 0; gx < 512; gx += 64) {
      for (let gy = 0; gy < 512; gy += 64) {
        fCtx.fillStyle = ((gx / 64 + gy / 64) % 2 === 0) ? '#0b1324' : '#080e1c';
        fCtx.fillRect(gx + 1, gy + 1, 62, 62);
      }
    }
    fCtx.strokeStyle = 'rgba(148,163,184,0.12)'; fCtx.lineWidth = 1;
    for (let g = 0; g <= 512; g += 64) {
      fCtx.beginPath(); fCtx.moveTo(g, 0); fCtx.lineTo(g, 512); fCtx.stroke();
      fCtx.beginPath(); fCtx.moveTo(0, g); fCtx.lineTo(512, g); fCtx.stroke();
    }
    const floorTex = new THREE.CanvasTexture(fCanvas);
    floorTex.wrapS = floorTex.wrapT = THREE.RepeatWrapping;
    floorTex.repeat.set(6, 3);
    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(44, 18),
      new THREE.MeshStandardMaterial({ map: floorTex, roughness: 0.28, metalness: 0.55 })
    );
    floor.rotation.x = -Math.PI / 2;
    scene.add(floor);

    const leftZone = new THREE.Mesh(
      new THREE.RingGeometry(4.4, 4.48, 4),
      new THREE.MeshBasicMaterial({ color: 0x22d3ee, transparent: true, opacity: 0.35, side: THREE.DoubleSide })
    );
    leftZone.rotation.x = -Math.PI / 2; leftZone.rotation.z = Math.PI / 4;
    leftZone.scale.set(1.35, 0.72, 1); leftZone.position.set(-4.8, 0.015, 0.1);
    scene.add(leftZone);

    const rightZone = new THREE.Mesh(
      new THREE.RingGeometry(2.2, 2.28, 4),
      new THREE.MeshBasicMaterial({ color: 0xf472b6, transparent: true, opacity: 0.4, side: THREE.DoubleSide })
    );
    rightZone.rotation.x = -Math.PI / 2; rightZone.rotation.z = Math.PI / 4;
    rightZone.scale.set(1.1, 0.9, 1); rightZone.position.set(5.4, 0.015, -0.35);
    scene.add(rightZone);

    // Glass penthouse balcony railing along the skyline window + subtle corner plants
    const railGlass = new THREE.Mesh(
      new THREE.PlaneGeometry(36, 0.85),
      new THREE.MeshPhysicalMaterial({ color: 0x38bdf8, transparent: true, opacity: 0.12, roughness: 0.1, metalness: 0.2 })
    );
    railGlass.position.set(0, 0.45, -3.9);
    scene.add(railGlass);
    const railTop = new THREE.Mesh(new THREE.BoxGeometry(36, 0.05, 0.08), new THREE.MeshStandardMaterial({ color: 0x94a3b8, metalness: 0.85, roughness: 0.2 }));
    railTop.position.set(0, 0.90, -3.9);
    scene.add(railTop);

    // Architectural overhead linear light fixtures
    const fixtureMat = new THREE.MeshBasicMaterial({ color: 0xe0f2fe });
    [-3.5, 0.5, 4.8].forEach(fx => {
      const bar = new THREE.Mesh(new THREE.BoxGeometry(2.6, 0.04, 0.12), fixtureMat);
      bar.position.set(fx, 3.6, -0.4);
      scene.add(bar);
    });

    // Potted modern office plants in the back corners
    [-7.2, 7.6].forEach(px => {
      const pot = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.16, 0.42, 12), new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.5 }));
      pot.position.set(px, 0.21, -2.6);
      const foliage = new THREE.Mesh(new THREE.DodecahedronGeometry(0.36, 1), new THREE.MeshStandardMaterial({ color: 0x15803d, roughness: 0.75 }));
      foliage.position.set(px, 0.62, -2.6); foliage.scale.set(1.0, 1.35, 1.0);
      scene.add(pot, foliage);
    });

    const runway = new THREE.Mesh(
      new THREE.PlaneGeometry(6.8, 0.22),
      new THREE.MeshBasicMaterial({ color: 0x34d399, transparent: true, opacity: 0.22, side: THREE.DoubleSide })
    );
    runway.rotation.x = -Math.PI / 2; runway.position.set(2.5, 0.014, 0.1);
    scene.add(runway);

    // Night City Skyline + Glass Mullions + Live LED Banner
    const skyCanvas = document.createElement('canvas');
    skyCanvas.width = 1024; skyCanvas.height = 256;
    const skyCtx = skyCanvas.getContext('2d');
    const skyGrad = skyCtx.createLinearGradient(0, 0, 0, 256);
    skyGrad.addColorStop(0, '#040814'); skyGrad.addColorStop(0.65, '#0b1630'); skyGrad.addColorStop(1, '#132242');
    skyCtx.fillStyle = skyGrad; skyCtx.fillRect(0, 0, 1024, 256);
    for (let b = 0; b < 46; b++) {
      const bw = 18 + (b * 13) % 34, bh = 55 + ((b * 47) % 145);
      const bx = b * 23 - 10, by = 256 - bh;
      skyCtx.fillStyle = (b % 3 === 0) ? '#070e1f' : '#0a142a';
      skyCtx.fillRect(bx, by, bw, bh);
      for (let wy = by + 8; wy < 246; wy += 10) {
        for (let wx = bx + 4; wx < bx + bw - 5; wx += 7) {
          if (((wx * 17 + wy * 31 + b) % 7) < 2) {
            skyCtx.fillStyle = ((wx + wy) % 5 === 0) ? 'rgba(56,189,248,0.55)' : 'rgba(253,224,71,0.42)';
            skyCtx.fillRect(wx, wy, 3, 5);
          }
        }
      }
    }
    const backWall = new THREE.Mesh(new THREE.PlaneGeometry(54, 11), new THREE.MeshBasicMaterial({ map: new THREE.CanvasTexture(skyCanvas) }));
    backWall.position.set(0, 4.4, -4.6);
    scene.add(backWall);

    const mullionMat = new THREE.MeshStandardMaterial({ color: 0x0f172a, roughness: 0.3, metalness: 0.8 });
    for (let mx = -14; mx <= 14; mx += 4.0) {
      const post = new THREE.Mesh(new THREE.BoxGeometry(0.14, 8.5, 0.14), mullionMat);
      post.position.set(mx, 4.1, -4.9);
      scene.add(post);
    }

    ledCanvas = document.createElement('canvas');
    ledCanvas.width = 1024; ledCanvas.height = 64;
    ledCtx = ledCanvas.getContext('2d');
    ledTex = new THREE.CanvasTexture(ledCanvas);
    const ledBoard = new THREE.Mesh(new THREE.PlaneGeometry(22, 0.72), new THREE.MeshBasicMaterial({ map: ledTex }));
    ledBoard.position.set(0, 3.35, -4.75);
    scene.add(ledBoard);

    // Tight Left Quant Pod (BTC, ETH, SOL, SHADOW_AI) & Far-Right Corner KALSHI MM Booth
    const layout = [
      { x: -4.8, z: -0.9, yaw:  0.40 },
      { x: -2.6, z: -0.9, yaw:  0.32 },
      { x: -3.7, z:  0.9, yaw:  0.38 },
      { x: -0.8, z:  0.15, yaw: 0.62 },
      { x:  5.4, z: -0.35, yaw: -1.25 }
    ];
    const hairColors = [0x1c1410, 0x2b1b12, 0x111111, 0x4a321f, 0x94a3b8];
    const skinColors = [0xf1c29b, 0xd49a6a, 0x7c4a26, 0xe8b48a, 0xf3cfb6];
    const torsoPts = [
      new THREE.Vector2(0.01, 0.00), new THREE.Vector2(0.16, 0.02),
      new THREE.Vector2(0.15, 0.16), new THREE.Vector2(0.19, 0.34),
      new THREE.Vector2(0.22, 0.48), new THREE.Vector2(0.18, 0.57),
      new THREE.Vector2(0.08, 0.60), new THREE.Vector2(0.01, 0.60)
    ];
    const torsoGeo = new THREE.LatheGeometry(torsoPts, 24);

    AGENTS.forEach((ag, i) => {
      const pos = layout[i], isMM = (i === 4);
      const g = new THREE.Group();
      g.position.set(pos.x, 0, pos.z); g.rotation.y = pos.yaw;

      if (isMM) {
        const podium = new THREE.Mesh(new THREE.BoxGeometry(3.4, 0.18, 2.4), new THREE.MeshStandardMaterial({ color: 0x1e1330, roughness: 0.3, metalness: 0.6 }));
        podium.position.set(0, 0.09, 0); g.add(podium);
        // Frosted glass privacy divider + glowing Exchange Tower behind Kalshi MM
        const glassDiv = new THREE.Mesh(
          new THREE.BoxGeometry(2.8, 1.05, 0.05),
          new THREE.MeshPhysicalMaterial({ color: 0xf472b6, transparent: true, opacity: 0.16, roughness: 0.15 })
        );
        glassDiv.position.set(0, 0.72, -1.05); g.add(glassDiv);
        const tower = new THREE.Mesh(
          new THREE.BoxGeometry(0.28, 2.1, 0.28),
          new THREE.MeshStandardMaterial({ color: 0x1e1330, emissive: 0xf472b6, emissiveIntensity: 0.35, metalness: 0.7, roughness: 0.25 })
        );
        tower.position.set(1.35, 1.15, -0.85); g.add(tower);
      }

      const deskW = isMM ? 2.6 : 1.75;
      const desk = new THREE.Mesh(new THREE.BoxGeometry(deskW, 0.10, 0.92), new THREE.MeshStandardMaterial({ color: isMM ? 0x161224 : 0x0f172a, roughness: 0.22, metalness: 0.82 }));
      desk.position.set(0, 0.78, 0.42); g.add(desk);
      // Realistic desk side cabinet/drawer + monitor stand + coffee mug & mouse
      const drawer = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.66, 0.74), new THREE.MeshStandardMaterial({ color: 0x111827, roughness: 0.45, metalness: 0.4 }));
      drawer.position.set(deskW / 2 - 0.22, 0.38, 0.40); g.add(drawer);
      const monStand = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.08, 0.26, 10), new THREE.MeshStandardMaterial({ color: 0x475569, metalness: 0.8, roughness: 0.25 }));
      monStand.position.set(0, 0.90, 0.68); g.add(monStand);
      const mug = new THREE.Mesh(new THREE.CylinderGeometry(0.045, 0.04, 0.095, 10), new THREE.MeshStandardMaterial({ color: 0xf8fafc, roughness: 0.35 }));
      mug.position.set(-deskW / 2 + 0.25, 0.88, 0.26); g.add(mug);
      const mouse = new THREE.Mesh(new THREE.CapsuleGeometry(0.028, 0.045, 6, 8), new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.3 }));
      mouse.rotation.x = Math.PI / 2; mouse.position.set(0.38, 0.84, 0.24); g.add(mouse);
      const edge = new THREE.Mesh(new THREE.BoxGeometry(deskW + 0.02, 0.03, 0.04), new THREE.MeshStandardMaterial({ color: ag.color, emissive: ag.color, emissiveIntensity: 1.5 }));
      edge.position.set(0, 0.78, 0.89); g.add(edge);

      const scrObj = makeMonitorScreen(i, ag.hex);
      screenCanvases.push(scrObj);
      const mon = new THREE.Mesh(new THREE.BoxGeometry(isMM ? 1.55 : 1.05, 0.44, 0.04), new THREE.MeshStandardMaterial({ map: scrObj.tex, emissiveMap: scrObj.tex, emissive: 0xffffff, emissiveIntensity: 0.95, roughness: 0.15 }));
      mon.position.set(0, 1.06, 0.68); mon.rotation.x = -0.22; g.add(mon);

      const wingMat = new THREE.MeshStandardMaterial({ color: 0x020617, emissive: ag.color, emissiveIntensity: 0.45, roughness: 0.2 });
      const wingOff = isMM ? 1.0 : 0.70;
      const wingL = new THREE.Mesh(new THREE.BoxGeometry(0.40, 0.36, 0.04), wingMat);
      wingL.position.set(-wingOff, 1.04, 0.56); wingL.rotation.y = 0.42;
      const wingR = new THREE.Mesh(new THREE.BoxGeometry(0.40, 0.36, 0.04), wingMat);
      wingR.position.set(wingOff, 1.04, 0.56); wingR.rotation.y = -0.42;
      g.add(wingL, wingR);

      let holoRing = null;
      if (i === 3 || i === 4) {
        holoRing = new THREE.Mesh(new THREE.TorusGeometry(isMM ? 0.68 : 0.45, 0.022, 10, 36), new THREE.MeshStandardMaterial({ color: ag.color, emissive: ag.color, emissiveIntensity: 2.0, transparent: true, opacity: 0.75 }));
        holoRing.position.set(0, 2.25, 0.1); holoRing.rotation.x = Math.PI / 2.2; g.add(holoRing);
      }

      const pl = new THREE.PointLight(ag.color, isMM ? 1.6 : 1.2, 5.0);
      pl.position.set(0, 1.35, 0.15); g.add(pl); deskLights.push(pl);

      const chair = new THREE.Mesh(new THREE.BoxGeometry(0.46, 0.68, 0.08), new THREE.MeshStandardMaterial({ color: 0x0f172a, roughness: 0.6 }));
      chair.position.set(0, 1.05, -0.48); g.add(chair);

      const nameBadge = makeLabelSprite(ag.title, ag.hex);
      nameBadge.scale.set(1.35, 0.34, 1); nameBadge.position.set(0, 2.02, 0.1); g.add(nameBadge);

      // Smooth Organic Human Trader
      const trader = new THREE.Group();
      const homeX = pos.x - Math.sin(pos.yaw) * 0.22;
      const homeZ = pos.z - Math.cos(pos.yaw) * 0.22;
      trader.position.set(homeX, 0, homeZ); trader.rotation.y = pos.yaw;

      const suitMat  = new THREE.MeshStandardMaterial({ color: ag.jacket, roughness: 0.48, metalness: 0.12 });
      const shirtMat = new THREE.MeshStandardMaterial({ color: 0xf8fafc, roughness: 0.65 });
      const tieMat   = new THREE.MeshStandardMaterial({ color: ag.color, emissive: ag.color, emissiveIntensity: 0.25, roughness: 0.35 });
      const pantsMat = new THREE.MeshStandardMaterial({ color: 0x0f172a, roughness: 0.6 });
      const beltMat  = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.3, metalness: 0.5 });
      const shoeMat  = new THREE.MeshStandardMaterial({ color: 0x09090b, roughness: 0.3, metalness: 0.2 });
      const skinMat  = new THREE.MeshStandardMaterial({ color: skinColors[i], roughness: 0.55 });
      const hairMat  = new THREE.MeshStandardMaterial({ color: hairColors[i], roughness: 0.72 });

      const legL = new THREE.Group(); legL.position.set(-0.095, 0.72, 0);
      const lTh = new THREE.Mesh(new THREE.CapsuleGeometry(0.066, 0.24, 6, 10), pantsMat); lTh.position.y = -0.16;
      const lCa = new THREE.Mesh(new THREE.CapsuleGeometry(0.056, 0.24, 6, 10), pantsMat); lCa.position.y = -0.44;
      const lSh = new THREE.Mesh(new THREE.CapsuleGeometry(0.05, 0.11, 8, 12), shoeMat); lSh.rotation.x = Math.PI / 2; lSh.position.set(0, -0.62, 0.04);
      legL.add(lTh, lCa, lSh);

      const legR = new THREE.Group(); legR.position.set(0.095, 0.72, 0);
      const rTh = new THREE.Mesh(new THREE.CapsuleGeometry(0.066, 0.24, 6, 10), pantsMat); rTh.position.y = -0.16;
      const rCa = new THREE.Mesh(new THREE.CapsuleGeometry(0.056, 0.24, 6, 10), pantsMat); rCa.position.y = -0.44;
      const rSh = new THREE.Mesh(new THREE.CapsuleGeometry(0.05, 0.11, 8, 12), shoeMat); rSh.rotation.x = Math.PI / 2; rSh.position.set(0, -0.62, 0.04);
      legR.add(rTh, rCa, rSh);
      trader.add(legL, legR);

      const upper = new THREE.Group(); upper.position.set(0, 0.74, 0); trader.add(upper);
      const torso = new THREE.Mesh(torsoGeo, suitMat); torso.scale.set(1.08, 1.0, 0.78); upper.add(torso);
      const belt = new THREE.Mesh(new THREE.TorusGeometry(0.155, 0.028, 10, 24), beltMat);
      belt.rotation.x = Math.PI / 2; belt.scale.set(1.08, 0.78, 1.0); belt.position.set(0, 0.05, 0); upper.add(belt);
      const shL = new THREE.Mesh(new THREE.SphereGeometry(0.095, 16, 16), suitMat); shL.position.set(-0.22, 0.51, 0);
      const shR = new THREE.Mesh(new THREE.SphereGeometry(0.095, 16, 16), suitMat); shR.position.set(0.22, 0.51, 0);
      const collar = new THREE.Mesh(new THREE.TorusGeometry(0.082, 0.024, 10, 20), shirtMat);
      collar.rotation.x = Math.PI / 2.2; collar.position.set(0, 0.59, 0.015);
      const tie = new THREE.Mesh(new THREE.CapsuleGeometry(0.022, 0.20, 8, 12), tieMat);
      tie.position.set(0, 0.42, 0.155); tie.rotation.x = -0.14;
      const neck = new THREE.Mesh(new THREE.CapsuleGeometry(0.058, 0.08, 10, 14), skinMat); neck.position.set(0, 0.65, 0.01);
      upper.add(shL, shR, collar, tie, neck);

      const headGrp = new THREE.Group(); headGrp.position.set(0, 0.82, 0.02); upper.add(headGrp);
      const head = new THREE.Mesh(new THREE.SphereGeometry(0.155, 24, 24), skinMat); head.scale.set(0.93, 1.09, 0.98); headGrp.add(head);
      const hairTop = new THREE.Mesh(new THREE.SphereGeometry(0.163, 20, 16, 0, Math.PI * 2, 0, Math.PI * 0.56), hairMat);
      hairTop.position.set(0, 0.022, -0.01); headGrp.add(hairTop);

      const scleraMat = new THREE.MeshBasicMaterial({ color: 0xf8fafc });
      const pupilMat  = new THREE.MeshBasicMaterial({ color: 0x09090b });
      [-0.05, 0.05].forEach(ex => {
        const sc = new THREE.Mesh(new THREE.SphereGeometry(0.022, 10, 10), scleraMat); sc.position.set(ex, 0.02, 0.135);
        const pu = new THREE.Mesh(new THREE.SphereGeometry(0.013, 8, 8), pupilMat); pu.position.set(ex, 0.02, 0.149);
        headGrp.add(sc, pu);
      });

      const armL = new THREE.Group(); armL.position.set(-0.265, 0.53, 0.02);
      const aL = new THREE.Mesh(new THREE.CapsuleGeometry(0.054, 0.34, 8, 12), suitMat); aL.position.set(0, -0.19, 0);
      const hL = new THREE.Mesh(new THREE.SphereGeometry(0.048, 12, 12), skinMat); hL.position.set(0, -0.42, 0);
      armL.add(aL, hL);
      const armR = new THREE.Group(); armR.position.set(0.265, 0.53, 0.02);
      const aR = new THREE.Mesh(new THREE.CapsuleGeometry(0.054, 0.34, 8, 12), suitMat); aR.position.set(0, -0.19, 0);
      const hR = new THREE.Mesh(new THREE.SphereGeometry(0.048, 12, 12), skinMat); hR.position.set(0, -0.42, 0);
      armR.add(aR, hR);
      upper.add(armL, armR);

      scene.add(trader); scene.add(g);
      desks3D.push({
        g, trader, upper, headGrp, armL, armR, legL, legR, wingMat, holoRing,
        baseColor: ag.color, homeX, homeZ, homeYaw: pos.yaw,
        targetX: homeX, targetZ: homeZ, mode: 'DESK',
        nextActionT: 1.5 + i * 1.4, huddleTimer: 0, celebrate: 0, shake: 0
      });
    });

    canvas.addEventListener('click', () => {
      spawnOrderTicket(state.bias === 'NO' ? 0xfb7185 : 0x34d399, false, state.bias === 'NO' ? 'NO ORDER' : 'YES ORDER');
    });

    resize3D();
    window.addEventListener('resize', resize3D);
    clock = new THREE.Clock();
    animate3D();
  }

  function updateScreensAndLed(t) {
    const biasCol = state.chop ? '#fbbf24' : (state.bias === 'YES' ? '#34d399' : (state.bias === 'NO' ? '#fb7185' : '#22d3ee'));
    screenCanvases.forEach((s, idx) => {
      const { sctx, sc, pts, tex } = s;
      if (Math.random() < 0.28) {
        const last = pts[pts.length - 1];
        const drift = state.bias === 'YES' ? -1.4 : (state.bias === 'NO' ? 1.4 : 0);
        pts.push(Math.max(14, Math.min(80, last + (Math.random() - 0.5) * 14 + drift))); pts.shift();
      }
      sctx.fillStyle = '#030816'; sctx.fillRect(0, 0, sc.width, sc.height);
      sctx.strokeStyle = idx === 4 ? '#f472b6' : biasCol; sctx.lineWidth = 2.5;
      sctx.beginPath();
      pts.forEach((p, k) => { const x = (k / (pts.length - 1)) * 220 + 8; if (k === 0) sctx.moveTo(x, p); else sctx.lineTo(x, p); });
      sctx.stroke();
      sctx.fillStyle = '#e2e8f0'; sctx.font = 'bold 12px monospace';
      sctx.fillText(AGENTS[idx].name + ' • ' + AGENTS[idx].role, 8, 16);
      tex.needsUpdate = true;
    });
    if (ledCtx) {
      ledCtx.fillStyle = '#030712'; ledCtx.fillRect(0, 0, 1024, 64);
      ledCtx.strokeStyle = state.chop ? '#fbbf24' : '#22d3ee'; ledCtx.lineWidth = 3; ledCtx.strokeRect(2, 2, 1020, 60);
      const txt = '  ₿ BTC 15M  •  📊 OKX FLOW  •  🧠 SHADOW_AI LIVE  •  🏛 KALSHI EXCHANGE SYNCED  ';
      ledCtx.fillStyle = state.chop ? '#fde68a' : '#67e8f9'; ledCtx.font = 'bold 26px monospace'; ledCtx.textBaseline = 'middle';
      const off = (t * 70) % 920;
      ledCtx.fillText(txt + txt, -off, 33);
      ledTex.needsUpdate = true;
    }
  }

  const sparkGeo = new THREE.BoxGeometry(0.07, 0.07, 0.07);
  function animate3D() {
    if (!state.running) return;
    animId = requestAnimationFrame(animate3D);
    if (!renderer || !scene || !camera) return;
    const dt = Math.min(0.05, clock.getDelta());
    const t = clock.getElapsedTime();

    screenTick += dt;
    if (screenTick > 0.07) { updateScreensAndLed(t); screenTick = 0; }

    camera.position.x = Math.sin(t * 0.3) * 0.25;
    camera.position.y = 2.05 + Math.cos(t * 0.4) * 0.06;
    camera.lookAt(-0.3, 1.05, 0);

    const biasHex = state.chop ? 0xfbbf24 : (state.bias === 'YES' ? 0x34d399 : (state.bias === 'NO' ? 0xfb7185 : 0x22d3ee));
    const hasOrder = activeOrbs.length > 0;

    desks3D.forEach((d, i) => {
      const spd = state.chop ? 6.0 : (hasOrder ? 18.0 : 12.0);
      if (i < 4) {
        if (d.mode === 'DESK') {
          d.nextActionT -= dt;
          if (d.nextActionT <= 0) {
            const visitIdx = (i + 1 + Math.floor(Math.random() * 3)) % 5;
            d.targetX = desks3D[visitIdx].homeX + (Math.random() - 0.5) * 0.9;
            d.targetZ = -1.6 - Math.random() * 0.6;
            d.mode = 'WALKING'; d.huddleTimer = 1.6 + Math.random() * 1.4;
          }
        } else if (d.mode === 'WALKING') {
          const dx = d.targetX - d.trader.position.x, dz = d.targetZ - d.trader.position.z;
          const dist = Math.hypot(dx, dz), walkSpeed = hasOrder ? 3.8 : 2.3;
          if (dist > 0.08) {
            d.trader.position.x += (dx / dist) * walkSpeed * dt;
            d.trader.position.z += (dz / dist) * walkSpeed * dt;
            d.trader.rotation.y += (Math.atan2(dx, dz) - d.trader.rotation.y) * Math.min(1, dt * 10);
            const stride = t * (hasOrder ? 13 : 9) + i * 2;
            d.legL.rotation.x = Math.sin(stride) * 0.65; d.legR.rotation.x = -Math.sin(stride) * 0.65;
            d.armL.rotation.x = -Math.sin(stride) * 0.55; d.armR.rotation.x = Math.sin(stride) * 0.55;
            d.trader.position.y = Math.abs(Math.sin(stride)) * 0.08 + 0.1;
          } else {
            const atHome = Math.hypot(d.trader.position.x - d.homeX, d.trader.position.z - d.homeZ) < 0.2;
            if (atHome) { d.trader.position.set(d.homeX, 0, d.homeZ); d.mode = 'DESK'; d.nextActionT = 3.5 + Math.random() * 4.5; }
            else { d.mode = 'HUDDLE'; }
          }
        } else if (d.mode === 'HUDDLE') {
          d.trader.rotation.y += (0 - d.trader.rotation.y) * Math.min(1, dt * 8);
          d.legL.rotation.x *= 0.85; d.legR.rotation.x *= 0.85;
          d.armL.rotation.x = -0.5 + Math.sin(t * 7 + i) * 0.25; d.armR.rotation.x = -0.5 + Math.cos(t * 7 + i) * 0.25;
          d.huddleTimer -= dt;
          if (d.huddleTimer <= 0) { d.targetX = d.homeX; d.targetZ = d.homeZ; d.mode = 'WALKING'; }
        }
      }
      if (d.mode === 'DESK' || i === 4) {
        const scan = Math.sin(t * (1.4 + i * 0.25) + i * 1.9);
        d.trader.rotation.y += ((d.homeYaw + scan * 0.12) - d.trader.rotation.y) * Math.min(1, dt * 8);
        d.headGrp.rotation.y = scan * 0.34;
        d.legL.rotation.x = 0; d.legR.rotation.x = 0;
        d.armL.position.y = 0.52 + Math.sin(t * spd + i) * 0.025;
        d.armR.position.y = 0.52 + Math.cos(t * spd + i) * 0.025;
        d.armL.rotation.x = -1.1; d.armR.rotation.x = -1.1;
        d.trader.position.y = Math.sin(t * 2.4 + i) * 0.02;
      }
      if (d.celebrate > 0) {
        d.celebrate -= dt;
        d.trader.position.y = Math.abs(Math.sin(t * 12 + i)) * 0.28 + 0.1;
        d.armL.rotation.x = -2.6; d.armR.rotation.x = -2.6;
      }
      if (d.holoRing) d.holoRing.rotation.z += dt * (hasOrder ? 4.5 : 1.4);
      if (i < 4) { d.wingMat.emissive.setHex(biasHex); deskLights[i].color.setHex(biasHex); }
    });

    for (let i = activeOrbs.length - 1; i >= 0; i--) {
      const o = activeOrbs[i]; o.p += dt * 1.15;
      const p = Math.min(1, o.p);
      const ease = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
      const curX = o.startX + (o.endX - o.startX) * ease;
      const curZ = o.startZ + (o.endZ - o.startZ) * ease;
      const curY = 1.35 + Math.sin(ease * Math.PI) * 1.65;
      o.mesh.position.set(curX, curY, curZ); o.light.position.set(curX, curY, curZ);
      o.trail.forEach((tm, idx) => {
        const tp = Math.max(0, ease - (idx + 1) * 0.045);
        tm.position.set(o.startX + (o.endX - o.startX) * tp, 1.35 + Math.sin(tp * Math.PI) * 1.65, o.startZ + (o.endZ - o.startZ) * tp);
      });
      if (o.p >= 1.0 && !o.impacted) {
        o.impacted = true;
        for (let rIdx = 0; rIdx < 2; rIdx++) {
          const ring = new THREE.Mesh(new THREE.RingGeometry(0.18 + rIdx * 0.12, 0.30 + rIdx * 0.12, 28), new THREE.MeshBasicMaterial({ color: o.hexColor, side: THREE.DoubleSide, transparent: true, opacity: 0.95 }));
          ring.rotation.x = -Math.PI / 2; ring.position.set(o.endX, 0.96, o.endZ);
          scene.add(ring); shockwaves.push({ mesh: ring, s: 1, spd: 5.5 + rIdx * 2.5 });
        }
        for (let sp = 0; sp < 16; sp++) {
          const sm = new THREE.Mesh(sparkGeo, new THREE.MeshBasicMaterial({ color: o.hexColor, transparent: true, opacity: 1 }));
          sm.position.set(o.endX, 1.15, o.endZ); scene.add(sm);
          sparks3D.push({ mesh: sm, vx: (Math.random() - 0.5) * 4.5, vy: 1.2 + Math.random() * 3.0, vz: (Math.random() - 0.5) * 4.5, life: 1.0 });
        }
        const badge = makeLabelSprite(o.blocked ? '🛡 BLOCKED' : '✓ FILLED', o.cssCol);
        badge.position.set(o.endX, 2.35, o.endZ); scene.add(badge); floatLabels.push({ mesh: badge, life: 1.4 });
      }
      if (o.p > 1.15) { scene.remove(o.mesh); scene.remove(o.light); o.trail.forEach(tm => scene.remove(tm)); activeOrbs.splice(i, 1); }
    }
    for (let i = shockwaves.length - 1; i >= 0; i--) {
      const sw = shockwaves[i]; sw.s += dt * sw.spd; sw.mesh.scale.set(sw.s, sw.s, 1); sw.mesh.material.opacity -= dt * 1.6;
      if (sw.mesh.material.opacity <= 0) { scene.remove(sw.mesh); shockwaves.splice(i, 1); }
    }
    for (let i = sparks3D.length - 1; i >= 0; i--) {
      const sp = sparks3D[i]; sp.mesh.position.x += sp.vx * dt; sp.mesh.position.y += sp.vy * dt; sp.mesh.position.z += sp.vz * dt; sp.vy -= 7.5 * dt; sp.life -= dt * 1.35; sp.mesh.material.opacity = Math.max(0, sp.life);
      if (sp.life <= 0) { scene.remove(sp.mesh); sparks3D.splice(i, 1); }
    }
    for (let i = floatLabels.length - 1; i >= 0; i--) {
      const fl = floatLabels[i]; fl.mesh.position.y += dt * 0.55; fl.life -= dt; fl.mesh.material.opacity = Math.min(1, Math.max(0, fl.life));
      if (fl.life <= 0) { scene.remove(fl.mesh); floatLabels.splice(i, 1); }
    }

    renderer.render(scene, camera);
  }

  window.CryptoTradingFloor = {
    markTradeAnimated: function (tradeId) { if (tradeId != null && tradeId !== '') animatedTradeIds.add(String(tradeId)); },
    triggerOrderDelivery: function (side) {
      const s = String(side || 'YES').toUpperCase();
      const isNo = s.includes('NO') || s.includes('SHORT') || s.includes('BELOW');
      state.bias = isNo ? 'NO' : 'YES';
      spawnOrderTicket(isNo ? 0xfb7185 : 0x34d399, false, isNo ? 'NO ORDER' : 'YES ORDER');
    },
    triggerEarlyHarvest: function () {
      desks3D.forEach(d => d.celebrate = 1.2);
      spawnOrderTicket(0x22d3ee, false, 'HARVEST 💰');
    },
    triggerSettlement: function (scenario) {
      const sc = String(scenario || '').toLowerCase();
      if (sc.includes('win')) desks3D.forEach(d => d.celebrate = 1.6);
    },
    triggerTrade: function (scenario) {
      spawnOrderTicket(0x34d399, false, 'YES ORDER');
      setTimeout(() => desks3D.forEach(d => d.celebrate = 1.4), 1800);
    },
    resize: resize3D,
    startAnimation: function () { if (!state.running) { state.running = true; if (clock) clock.getDelta(); animate3D(); } },
    stopAnimation: function () { state.running = false; if (animId) { cancelAnimationFrame(animId); animId = null; } }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => setTimeout(init3DFloor, 180));
  } else {
    setTimeout(init3DFloor, 180);
  }
})();
