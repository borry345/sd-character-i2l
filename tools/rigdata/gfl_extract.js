// get-game-asset/render/renderer.html 위에 덧붙여 쓰는 추출 함수.
// 위키 가젯의 pixi.js + Spine 2.1 런타임을 그대로 써서 자세 하나의 전체 그림, 슬롯별 그림, 뼈 위치를 뽑는다.
(function () {
  var SR = PIXI.spine.SpineRuntime;
  var renderer = null, stage = null, spine = null, data = null, skelJson = null, baseVisible = [];

  function loadImage(url) {
    return new Promise(function (resolve, reject) {
      var img = new Image();
      img.onload = function () { resolve(img); };
      img.onerror = function () { reject(new Error("image load failed: " + url)); };
      img.src = url;
    });
  }
  function fetchOk(url) {
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status + " " + url);
      return r;
    });
  }
  // renderer.js 와 같다: '{' 로 시작하면 JSON, 아니면 Spine 2.1 바이너리
  function parseSkeleton(buf) {
    var bytes = new Uint8Array(buf);
    if (bytes.length && bytes[0] === 0x7b) return JSON.parse(new TextDecoder("utf-8").decode(bytes));
    var bin = new SkeletonBinary();
    bin.data = bytes;
    bin.initJson();
    return bin.json;
  }

  // opts: {skel, atlas, png}
  window.rigLoad = function (opts) {
    return Promise.all([
      fetchOk(opts.skel).then(function (r) { return r.arrayBuffer(); }),
      fetchOk(opts.atlas).then(function (r) { return r.text(); }),
      loadImage(opts.png)
    ]).then(function (res) {
      skelJson = parseSkeleton(res[0]);
      var baseTexture = new PIXI.BaseTexture(res[2]);
      var atlas = new SR.Atlas(res[1], function (line, cb) { cb(baseTexture); });
      var parser = new SR.SkeletonJsonParser(new SR.AtlasAttachmentParser(atlas));
      data = parser.readSkeletonData(skelJson, "chibi");
      if (!renderer) {
        renderer = new PIXI.WebGLRenderer(16, 16, { transparent: true, preserveDrawingBuffer: true, antialias: true });
        document.body.appendChild(renderer.view);
        stage = new PIXI.Container();
      }
      fresh();
      return { animations: data.animations.map(function (a) { return { name: a.name, duration: a.duration }; }) };
    });
  };

  // pixi-spine 은 슬롯의 스프라이트를 아틀라스 조각 이름으로 캐시해서, 같은 조각을 다른 변환으로 쓰는
  // 첨부물(예: FNC mouth7 = mouth6 조각을 90도로)이 먼저 만든 쪽 변환으로 그려진다. 자세마다 새로 만든다.
  function fresh() {
    stage.removeChildren();
    if (spine) spine.destroy();
    spine = new PIXI.spine.Spine(data);
    spine.autoUpdate = false;
    stage.addChild(spine);
  }

  function setPose(anim, t) {
    spine.state.clearTracks();
    spine.skeleton.setToSetupPose();
    if (anim) spine.state.setAnimationByName(0, anim, true);
    spine.update(anim ? t : 0);
  }

  window.rigSkeletonJson = function () { return JSON.stringify(skelJson); };

  // anim 이 null 이면 기본 자세(setup pose), 아니면 renderer.js 의 pose() 와 같은 방법으로 t 초 자세.
  // replayFps 를 주면 renderer.js 의 loadChibi 처럼 모든 애니메이션의 모든 프레임을 먼저 돌린 뒤 자세를 잡는다
  // (원본 렌더러의 캐시 상태 재현, 검사용)
  window.rigPose = function (anim, t, replayFps) {
    fresh();
    if (replayFps) {
      data.animations.forEach(function (a) {
        var n = Math.max(1, Math.round(a.duration * replayFps));
        for (var i = 0; i < n; i++) setPose(a.name, i / replayFps);
      });
    }
    setPose(anim, t);
    fixSprites();
    baseVisible = spine.slotContainers.map(function (c) { return c.visible; });
    var b = spine.getLocalBounds();
    return { x: b.x, y: b.y, width: b.width, height: b.height };
  };

  function fixSprites() {
    // pixi-spine 은 첨부물 종류가 region ↔ mesh 로 "바뀔 때만" 이전 스프라이트·메시를 숨기고 컨테이너 변환을 되돌린다.
    // 새로 만든 인스턴스의 첫 갱신은 바뀐 것으로 보지 않아서, 만들 때 생긴 기본 자세의 region 스프라이트가 mesh 와
    // 함께 보인다 (Jill Reye1: Reye2 스프라이트가 남음). 지금 첨부물의 것만 보이게 하고, mesh 면 컨테이너를 단위 변환으로.
    spine.skeleton.slots.forEach(function (sl, i) {
      var a = sl.attachment;
      if (!a) return;
      var isMesh = a.type === 2 || a.type === 3;
      var keep = isMesh ? (sl.meshes && sl.meshes[a.name]) : (sl.sprites && a.rendererObject && sl.sprites[a.rendererObject.name]);
      Object.keys(sl.sprites || {}).forEach(function (k) { sl.sprites[k].visible = sl.sprites[k] === keep; });
      Object.keys(sl.meshes || {}).forEach(function (k) { sl.meshes[k].visible = sl.meshes[k] === keep; });
      if (isMesh) {
        var c = spine.slotContainers[i];
        c.position.set(0, 0); c.scale.set(1, 1); c.rotation = 0;
      }
    });
  }

  // 학습용 자세 바꾸기 (rigPose 다음에): [[뼈 이름, 더할 회전(도)], ...] 만큼 뼈의 로컬 회전을 바꾸고 다시 계산.
  // 애니메이션 트랙을 비워서 다시 덮어쓰지 않게 해요. 숨긴 슬롯(baseVisible)은 그대로.
  window.rigBend = function (pairs) {
    var sk = spine.skeleton;
    pairs.forEach(function (p) {
      var bone = sk.findBone(p[0]);
      if (!bone) throw new Error("bone not found: " + p[0]);
      bone.rotation += p[1];
    });
    spine.state.clearTracks();
    spine.update(0);
    fixSprites();
    var b = spine.getLocalBounds();
    return { x: b.x, y: b.y, width: b.width, height: b.height };
  };

  // 이름이 목록에 있는 슬롯을 이번 자세에서 숨김 (rigPose 다음에 불러요. 학습용으로 무기를 빼고 그릴 때)
  window.rigHide = function (names) {
    var set = {};
    names.forEach(function (n) { set[n] = true; });
    spine.skeleton.slots.forEach(function (sl, i) { if (set[sl.data.name]) baseVisible[i] = false; });
  };

  window.rigCanvas = function (w, h, ox, oy) {
    renderer.resize(w, h);
    spine.position.set(ox, oy);
  };

  // slot < 0 이면 전체, 아니면 그 슬롯만 보이게 그린다
  window.rigRender = function (slot) {
    spine.slotContainers.forEach(function (c, i) { c.visible = baseVisible[i] && (slot < 0 || i === slot); });
    renderer.render(stage);
    spine.slotContainers.forEach(function (c, i) { c.visible = baseVisible[i]; });
    return renderer.view.toDataURL("image/png");
  };

  var TYPES = ["region", "boundingbox", "mesh", "skinnedmesh"];
  // 슬롯·뼈 정보. 좌표는 스켈레톤 기준(y 아래가 +), 이미지 좌표 = 원점 + 이 값
  window.rigInfo = function () {
    var sk = spine.skeleton;
    // 뒤 → 앞 (먼저 그리는 것이 뒤). 슬롯 객체 또는 번호일 수 있다
    var order = sk.drawOrder.map(function (d) { return typeof d === "number" ? d : sk.slots.indexOf(d); });
    var slots = sk.slots.map(function (s, i) {
      var a = s.attachment;
      var o = {
        index: i, name: s.data.name, bone: s.data.boneData.name,
        attachment: a ? a.name : null, type: a ? TYPES[a.type] : null,
        visible: baseVisible[i], blend: s.data.blendMode || "normal",
        color: [s.r, s.g, s.b, s.a], draw: order.indexOf(i)
      };
      if (a && a.type === 0) o.region = { x: a.x, y: a.y, rotation: a.rotation, width: a.width, height: a.height,
                                          scaleX: a.scaleX, scaleY: a.scaleY };
      return o;
    });
    var bones = sk.bones.map(function (b) {
      return {
        name: b.data.name, parent: b.parent ? b.parent.data.name : null, length: b.data.length,
        x: b.worldX, y: b.worldY, rotation: b.worldRotation,
        m: [b.m00, b.m01, b.m10, b.m11]
      };
    });
    return { slots: slots, bones: bones };
  };
})();
