// get-game-asset-ak/render/renderer.html 위에 덧붙여 쓰는 추출 함수 (Arknights, spine-ts 3.8 WebGL).
// gfl_extract.js 와 같은 함수 이름(rigLoad, rigPose, rigCanvas, rigRender, rigInfo, rigSkeletonJson)이라
// gfl_extract.py 의 자세 추출·원본 비교 코드를 그대로 쓸 수 있어요.
// 원본 renderer.js 처럼 자세를 잡을 때마다 기본 자세에서 다시 시작해요(상태가 남지 않음).
(function () {
  var canvas = document.createElement("canvas");
  canvas.width = canvas.height = 16;
  document.body.appendChild(canvas);
  var ctx = new spine.webgl.ManagedWebGLRenderingContext(canvas, {
    alpha: true, premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: true
  });
  var gl = ctx.gl;
  var scene = new spine.webgl.SceneRenderer(canvas, ctx, true);
  var cur = null;            // {skeleton, state, data, textures}
  var region = {width: 16, height: 16, origin: [0, 0]};
  var baseAlpha = [];

  function loadImage(url) {
    return new Promise(function (resolve, reject) {
      var img = new Image();
      img.onload = function () { resolve(img); };
      img.onerror = function () { reject(new Error("image load failed: " + url)); };
      img.src = url;
    });
  }
  function fetchOk(url) {
    return fetch(url).then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status + " " + url); return r; });
  }
  function atlasPages(text) {
    var lines = text.split(/\r?\n/), pages = [], expect = true;
    for (var i = 0; i < lines.length; i++) {
      var l = lines[i].trim();
      if (!l) { expect = true; continue; }
      if (expect) { pages.push(l); expect = false; }
    }
    return pages;
  }

  // opts: {skel, atlas, dir, png}  (원본 renderer.js 의 loadChibi 와 같은 보완: 텍스처 이름, 이름 끝 공백)
  window.rigLoad = function (opts) {
    return Promise.all([
      fetchOk(opts.skel).then(function (r) { return r.arrayBuffer(); }),
      fetchOk(opts.atlas).then(function (r) { return r.text(); })
    ]).then(function (res) {
      var atlasText = res[1], pages = atlasPages(atlasText);
      return Promise.all(pages.map(function (p) {
        var url = opts.dir + "/" + encodeURIComponent(p);
        return loadImage(url).catch(function (e) {
          if (pages.length !== 1 || !opts.png) throw e;
          return loadImage(opts.png);
        }).then(function (img) { return [p, img]; });
      })).then(function (imgs) {
        if (cur) cur.textures.forEach(function (t) { t.dispose(); });
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
        var textures = [], byName = {};
        imgs.forEach(function (pi) { var t = new spine.webgl.GLTexture(ctx, pi[1]); textures.push(t); byName[pi[0]] = t; });
        var atlas = new spine.TextureAtlas(atlasText, function (p) { return byName[p]; });
        var findRegion = atlas.findRegion;
        atlas.findRegion = function (name) { return findRegion.call(atlas, name) || findRegion.call(atlas, name.trim()); };
        var bytes = new Uint8Array(res[0]), loader = new spine.AtlasAttachmentLoader(atlas), data;
        if (bytes.length && bytes[0] === 0x7b) {
          var sj = new spine.SkeletonJson(loader); sj.scale = 1;
          data = sj.readSkeletonData(new TextDecoder("utf-8").decode(bytes));
        } else {
          var bin = new spine.SkeletonBinary(loader); bin.scale = 1;
          data = bin.readSkeletonData(bytes);
        }
        cur = {data: data, skeleton: new spine.Skeleton(data),
               state: new spine.AnimationState(new spine.AnimationStateData(data)), textures: textures};
        return {animations: data.animations.map(function (a) { return {name: a.name, duration: a.duration}; })};
      });
    });
  };

  // 뼈·슬롯 이름 정도의 가벼운 스켈레톤 정보 (spine-ts 는 바이너리를 JSON 으로 바꾸지 않아요)
  window.rigSkeletonJson = function () {
    var d = cur.data;
    return JSON.stringify({
      spine: d.version, bones: d.bones.map(function (b) { return {name: b.name, parent: b.parent ? b.parent.name : null, length: b.length}; }),
      slots: d.slots.map(function (s) { return {name: s.name, bone: s.boneData.name, attachment: s.attachmentName}; }),
      skins: d.skins.map(function (s) { return s.name; }),
      animations: d.animations.map(function (a) { return a.name; })
    });
  };

  // anim 이 null 이면 기본 자세(setup pose), 아니면 원본 renderer.js 의 pose() 와 같은 방법으로 t 초 자세
  window.rigPose = function (anim, t) {
    var s = cur.skeleton, st = cur.state;
    st.clearTracks();
    s.setToSetupPose();
    if (anim) { st.setAnimation(0, anim, true); st.update(t); st.apply(s); }
    s.updateWorldTransform();
    baseAlpha = s.slots.map(function (sl) { return sl.color.a; });
    return {x: 0, y: 0, width: 0, height: 0};
  };

  window.rigCanvas = function (w, h, ox, oy) { region = {width: w, height: h, origin: [ox, oy]}; };

  function draw() {
    if (canvas.width !== region.width || canvas.height !== region.height) {
      canvas.width = region.width; canvas.height = region.height;
    }
    gl.viewport(0, 0, region.width, region.height);
    scene.camera.viewportWidth = region.width; scene.camera.viewportHeight = region.height;
    scene.camera.position.x = region.width / 2 - region.origin[0];
    scene.camera.position.y = region.origin[1] - region.height / 2;
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    scene.begin();
    scene.drawSkeleton(cur.skeleton, true);
    scene.end();
  }

  // slot < 0 이면 전체, 아니면 그 슬롯만 (다른 슬롯은 알파를 잠깐 0 으로. 클리핑 슬롯은 그대로 둬서 잘림은 유지)
  window.rigRender = function (slot) {
    var slots = cur.skeleton.slots;
    if (slot >= 0) slots.forEach(function (sl, i) { if (i !== slot) sl.color.a = 0; });
    draw();
    slots.forEach(function (sl, i) { sl.color.a = baseAlpha[i]; });
    return canvas.toDataURL("image/png");
  };

  // 빠른 라벨 지도 (슬롯별 그림을 저장하지 않는 자세용): 슬롯마다 그려서 알파만 바로 읽고, 브라우저 안에서
  // rigcommon.label_map 과 같은 계산(앞 → 뒤로 "보이는 양 = 알파 × 앞이 덮지 않은 비율"이 가장 큰 슬롯, 전체 알파 < 0.5 면 배경).
  // 돌려주는 것: 픽셀마다 슬롯 번호 + 1 (0 = 배경, 16비트, base64), 슬롯별 알파 > 0 픽셀 수.
  window.rigLabels = function () {
    var sk = cur.skeleton, slots = sk.slots, W = region.width, H = region.height, n = W * H;
    var remain = new Float32Array(n).fill(1), best = new Float32Array(n), label = new Uint16Array(n);
    var px = new Uint8Array(n * 4), counts = {};
    var order = sk.drawOrder.map(function (s) { return slots.indexOf(s); });  // 뒤 → 앞
    for (var k = order.length - 1; k >= 0; k--) {                                // 앞 → 뒤
      var i = order[k], sl = slots[i], a = sl.getAttachment(), ty = typeOf(a);
      if (!(ty === "region" || ty === "mesh") || !sl.bone.active || baseAlpha[i] <= 0) continue;
      slots.forEach(function (o, j) { if (j !== i) o.color.a = 0; });
      draw();
      slots.forEach(function (o, j) { o.color.a = baseAlpha[j]; });
      gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, px);
      var cnt = 0;
      for (var y = 0; y < H; y++) {
        var src = (H - 1 - y) * W * 4, dst = y * W;   // readPixels 는 아래 줄부터
        for (var x = 0; x < W; x++) {
          var al = px[src + x * 4 + 3];
          if (al === 0) continue;
          cnt++;
          var f = al / 255, idx = dst + x, vis = f * remain[idx];
          if (vis > best[idx]) { best[idx] = vis; label[idx] = i + 1; }
          remain[idx] *= (1 - f);
        }
      }
      if (cnt) counts[i] = cnt;
    }
    for (var q = 0; q < n; q++) if (1 - remain[q] < 0.5) label[q] = 0;
    var bytes = new Uint8Array(label.buffer), bin = "";
    for (var c = 0; c < bytes.length; c += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(c, c + 0x8000));
    return {labels: btoa(bin), counts: counts};
  };

  function typeOf(a) {
    if (!a) return null;
    if (a instanceof spine.RegionAttachment) return "region";
    if (a instanceof spine.MeshAttachment) return "mesh";
    if (a instanceof spine.ClippingAttachment) return "clipping";
    if (a instanceof spine.BoundingBoxAttachment) return "boundingbox";
    if (a instanceof spine.PathAttachment) return "path";
    if (a instanceof spine.PointAttachment) return "point";
    return "other";
  }
  var BLEND = ["normal", "additive", "multiply", "screen"];

  // 슬롯·뼈 정보. 좌표는 원점 기준 그림 방향(x 오른쪽, y 아래) — spine-ts 는 y 위쪽이 + 라서 뒤집어요.
  window.rigInfo = function () {
    var sk = cur.skeleton;
    var order = sk.drawOrder.map(function (s) { return sk.slots.indexOf(s); });
    var slots = sk.slots.map(function (s, i) {
      var a = s.getAttachment(), ty = typeOf(a);
      var drawable = (ty === "region" || ty === "mesh") && s.bone.active;
      var o = {index: i, name: s.data.name, bone: s.data.boneData.name, attachment: a ? a.name : null, type: ty,
               visible: drawable && sk.color.a * s.color.a * (a.color ? a.color.a : 1) > 0,
               blend: BLEND[s.data.blendMode] || "normal", color: [s.color.r, s.color.g, s.color.b, s.color.a],
               draw: order.indexOf(i)};
      if (ty === "region") o.region = {x: a.x, y: a.y, rotation: a.rotation, width: a.width, height: a.height,
                                       scaleX: a.scaleX, scaleY: a.scaleY};
      return o;
    });
    var bones = sk.bones.map(function (b) {
      return {name: b.data.name, parent: b.parent ? b.parent.data.name : null, length: b.data.length,
              x: b.worldX, y: -b.worldY, rotation: -b.getWorldRotationX(), m: [b.a, b.b, -b.c, -b.d], active: b.active};
    });
    return {slots: slots, bones: bones};
  };
})();
