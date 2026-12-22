(() => {
  "use strict";

  const loginCanvas = document.getElementById("pelicanScene");
  const canvas = loginCanvas || document.getElementById("workbenchPelicanCanvas");
  if (!canvas) return;

  const pet = loginCanvas ? null : canvas.closest("#shellPet");
  if (!loginCanvas && !pet) return;
  const loginShell = canvas.closest(".login-shell");
  const visual = (pet
    ? canvas.closest(".shell-pet-visual")
    : loginShell?.querySelector(".login-visual")) || canvas.parentElement;
  const mobileLayout = window.matchMedia("(max-width: 760px)");
  const fullTurn = 2 * Math.PI;
  const defaultYaw = 0.19;
  const sceneWidth = 5.3;
  const sceneHeight = 4.37;
  const greetingDuration = 0.26;
  const cityAtmosphere = { id: "city", sky: [[0.64, 0.76, 0.77], [0.98, 0.84, 0.65]], fog: [0.82, 0.78, 0.68] };
  const reducedMotion = { matches: false, addEventListener() {} };
  const reactions = {
    idle: { gaze: 0, pitch: 0, cadence: 3.8 },
    account: { gaze: 2.18, pitch: 0.045, cadence: 2.85 },
    password: { gaze: -0.39, pitch: 0.13, cadence: 3.25 },
    submitting: { gaze: 0, pitch: -0.07, cadence: 7.35 },
    error: { gaze: 0.62, pitch: -0.19, cadence: 0.35 },
    success: { gaze: 0.16, pitch: 0.105, cadence: 9.2 }
  };
  const lightByLandscape = {
    city: { color: [1, 1, 1], shadow: [0.20, 0.25, 0.20], bump: 0.014 },
    beach: { color: [1.05, 1.01, 0.96], shadow: [0.33, 0.25, 0.17], bump: 0.019 },
    desert: { color: [1.10, 1.00, 0.87], shadow: [0.38, 0.21, 0.11], bump: 0.028 },
    night: { color: [0.72, 0.82, 1.08], shadow: [0.06, 0.09, 0.18], bump: 0.011 },
    snow: { color: [0.93, 1.02, 1.10], shadow: [0.20, 0.36, 0.47], bump: 0.019 }
  };

  if (pet) {
    initializePet();
    return;
  }

  let scene;
  let animationFrame = 0;
  let animationTime = 0;
  let lastFrame = 0;
  let onScreen = true;
  let reaction = reactions.idle;
  let reactionTime = 0;
  let cadence = reaction.cadence;
  let gaze = reaction.gaze;
  let pitch = reaction.pitch;
  let surge = 0;
  let turn = -0.38;
  let distance = 0;
  let previousDistance;
  let previousPaused;
  let hover = null;
  let lastHover = null;
  let greetUntil = 0;
  let hoverStrength = 0;
  let hoverYaw = 0;
  let hoverElevation = 0;
  let stuntTime = 1;
  const stuntLength = 1.15;
  const light = [...lightByLandscape.city.color];
  const shadowColor = [...lightByLandscape.city.shadow];
  let bump = lightByLandscape.city.bump;

  function modelScale(width, height) {
    return Math.min(width / sceneWidth, height / sceneHeight);
  }

  function motionInactive() {
    return reducedMotion.matches || document.hidden || !onScreen || !scene;
  }

  function publishMotion() {
    const inactive = motionInactive();
    if (distance === previousDistance && inactive === previousPaused) return;
    previousDistance = distance;
    previousPaused = inactive;
    document.dispatchEvent(new CustomEvent("pelican:motion", { detail: { distance, paused: inactive } }));
  }

  function scheduleDraw() {
    if (!scene || animationFrame || document.hidden || !onScreen) return;
    animationFrame = requestAnimationFrame(draw);
  }

  function draw(now) {
    animationFrame = 0;
    const paused = reducedMotion.matches;
    const atmosphere = scene.current(distance);
    if (loginShell && loginShell.dataset.landscape !== atmosphere.id) loginShell.dataset.landscape = atmosphere.id;
    if (!paused && lastFrame) {
      const elapsed = Math.min(now - lastFrame, 50) / 1000;
      animationTime += elapsed;
      reactionTime += elapsed;
      stuntTime = Math.min(stuntTime + elapsed, stuntLength);
      const stuntWave = Math.sin(Math.PI * (stuntTime / stuntLength));
      const adjustment = 1 - Math.exp(-elapsed * 7);
      const lightAdjustment = 1 - Math.exp(-elapsed * 3);
      const currentLight = lightByLandscape[atmosphere.id] || lightByLandscape.city;
      for (let channel = 0; channel < 3; channel++) {
        light[channel] += (currentLight.color[channel] - light[channel]) * lightAdjustment;
        shadowColor[channel] += (currentLight.shadow[channel] - shadowColor[channel]) * lightAdjustment;
      }
      bump += (currentLight.bump - bump) * lightAdjustment;
      const recentHover = animationTime < greetUntil ? lastHover : null;
      const greetingTarget = hover || recentHover;
      hoverStrength += ((greetingTarget ? 1 : 0) - hoverStrength) * adjustment;
      hoverYaw += ((hover?.x || 0) * 0.14 - hoverYaw) * adjustment;
      hoverElevation += ((hover?.y || 0) * 0.065 - hoverElevation) * adjustment;
      const easingAfterError = reaction === reactions.error && reactionTime >= 1.1;
      const easingAfterArrival = reaction === reactions.success && reactionTime >= 0.85;
      const currentReaction = easingAfterError || easingAfterArrival ? reactions.idle : reaction;
      const greeting = currentReaction === reactions.idle ? hoverStrength : 0;
      const ridingNormally = currentReaction === reactions.idle
        || currentReaction === reactions.account || currentReaction === reactions.password;
      cadence += (currentReaction.cadence + (ridingNormally ? hoverStrength * 3.5 : 0) + stuntWave * 5.2 - cadence) * adjustment;
      gaze += (currentReaction.gaze + greeting * (0.96 - (greetingTarget?.x || 0) * 0.38) + stuntWave * 0.45 - gaze) * adjustment;
      pitch += (currentReaction.pitch + greeting * (0.095 + (greetingTarget?.y || 0) * 0.135) + stuntWave * 0.22 - pitch) * adjustment;
      const advance = elapsed * cadence;
      distance += advance / reactions.idle.cadence;
      turn = (turn + advance) % fullTurn;
      const launch = Math.sin(Math.PI * Math.min(reactionTime * 5, 1) / 2);
      const successSurge = reaction === reactions.success
        ? 0.26 * launch * Math.max(1 - reactionTime * 0.65, 0)
        : 0;
      surge += (Math.max(successSurge, 0.18 * greeting, 0.32 * stuntWave) - surge) * adjustment;
    }
    const stuntProgress = Math.min(stuntTime / stuntLength, 1);
    const wheelie = Math.pow(Math.sin(Math.PI * stuntProgress), 1.45);
    lastFrame = paused ? 0 : now;
    if (scene.render({
      time: animationTime,
      turn,
      gaze,
      pitch,
      yaw: defaultYaw + 0.037 * Math.sin(animationTime * 0.56) + hoverYaw,
      elevation: 0.205 - hoverElevation,
      surge,
      wheelie,
      light,
      shadowColor,
      roadBump: bump * Math.sin(distance * 9),
      distance,
      atmosphere
    })) {
      if (canvas.dataset.ready !== "true") {
        canvas.dataset.ready = "true";
      }
      publishMotion();
    }
    if (!paused) scheduleDraw();
  }

  function showFallback() {
    delete canvas.dataset.ready;
    resetHover();
    publishMotion();
  }

  function initialize() {
    scene = createScene(window.createPelicanLandscape);
    lastFrame = 0;
    if (scene) scheduleDraw();
    else showFallback();
  }

  function setReaction(state) {
    if (typeof state !== "string" || !Object.prototype.hasOwnProperty.call(reactions, state)) return;
    if (canvas.dataset.sceneState === state) return;
    reaction = reactions[state];
    reactionTime = 0;
    canvas.dataset.sceneState = state;
    if (!reducedMotion.matches) scheduleDraw();
  }

  setReaction(loginShell?.dataset.sceneState || "idle");
  document.addEventListener("login:scene", ({ detail }) => setReaction(detail));

  function trackHover(event) {
    if (motionInactive() || canvas.dataset.ready !== "true") return;
    if (event.pointerType !== "mouse" && (event.pointerType !== "pen" || event.buttons)) return;
    const { left, top, width, height } = visual.getBoundingClientRect();
    const size = modelScale(width, height);
    const x = (event.clientX - left - width / 2) / size;
    const y = (height / 2 - event.clientY + top) / size;
    const body = Math.hypot((x + 0.12) / 1.63, (y - 0.65) / 0.7);
    const head = Math.hypot((x - 1.22) / 1.21, (y - 1.61) / 0.58);
    if (Math.min(body, head) > (hover ? 1.12 : 1)) {
      clearHover();
      return;
    }
    hover = { x: Math.max(-1, Math.min(1, x / 2)), y: Math.max(-1, Math.min(1, y - 0.9)) };
    lastHover = hover;
    greetUntil = animationTime + greetingDuration;
    if (canvas.dataset.hovered !== "true") canvas.dataset.hovered = "true";
  }

  function clearHover() {
    hover = null;
    delete canvas.dataset.hovered;
  }

  function resetHover() {
    clearHover();
    greetUntil = 0;
  }

  visual.addEventListener("pointerenter", trackHover);
  visual.addEventListener("pointermove", trackHover);
  visual.addEventListener("pointerleave", clearHover);
  visual.addEventListener("pointercancel", clearHover);
  visual.addEventListener("click", () => {
    if (motionInactive() || canvas.dataset.ready !== "true") return;
    stuntTime = 0;
    scheduleDraw();
  });
  const updateMotionPreference = () => {
    lastFrame = 0;
    if (reducedMotion.matches) resetHover();
    publishMotion();
    scheduleDraw();
  };
  if (reducedMotion.addEventListener) reducedMotion.addEventListener("change", updateMotionPreference);
  document.addEventListener("visibilitychange", () => {
    lastFrame = 0;
    if (document.hidden) {
      resetHover();
      cancelAnimationFrame(animationFrame);
      animationFrame = 0;
    } else {
      scheduleDraw();
    }
    publishMotion();
  });
  if ("IntersectionObserver" in window) {
    const intersection = new IntersectionObserver(([entry]) => {
      onScreen = entry.isIntersecting;
      lastFrame = 0;
      if (!onScreen) {
        resetHover();
        cancelAnimationFrame(animationFrame);
        animationFrame = 0;
      }
      publishMotion();
      scheduleDraw();
    });
    intersection.observe(canvas);
  }
  if ("ResizeObserver" in window) {
    const observer = new ResizeObserver(scheduleDraw);
    observer.observe(canvas);
    if (visual !== canvas) observer.observe(visual);
  } else window.addEventListener("resize", scheduleDraw);
  canvas.addEventListener("webglcontextlost", (event) => {
    event.preventDefault();
    cancelAnimationFrame(animationFrame);
    animationFrame = 0;
    scene = null;
    showFallback();
  });
  canvas.addEventListener("webglcontextrestored", initialize);
  initialize();

  function initializePet() {
    const greetingLength = 1.05;
    const boostLength = 1.15;
    const pedalSpeed = 3.2;
    const minimumFrameTime = 16;
    const petLighting = lightByLandscape.city;
    let rider;
    let frame = 0;
    let lastFrame = null;
    let rideTime = 0;
    let pedalAngle = 0;
    let wheelAngle = 0;
    let greetingTime = greetingLength;
    let boostTime = boostLength;

    function visible() {
      return !pet.hidden && !document.hidden;
    }

    function schedule() {
      if (frame || !visible()) return;
      frame = requestAnimationFrame(drawPet);
    }

    function stopPet() {
      lastFrame = null;
      greetingTime = greetingLength;
      delete canvas.dataset.hovered;
      cancelAnimationFrame(frame);
      frame = 0;
    }

    function drawPet(now) {
      frame = 0;
      if (!visible()) return;
      if (rider === undefined) rider = createScene();
      if (!rider) return;

      const paused = reducedMotion.matches;
      if (!paused && lastFrame !== null) {
        const frameTime = now - lastFrame;
        if (frameTime < minimumFrameTime) {
          schedule();
          return;
        }
        const elapsed = Math.min(frameTime, 80) / 1000;
        rideTime += elapsed;
        greetingTime = Math.min(greetingTime + elapsed, greetingLength);
        boostTime = Math.min(boostTime + elapsed, boostLength);
        const greetWave = Math.sin(Math.PI * greetingTime / greetingLength);
        const boostWave = Math.sin(Math.PI * boostTime / boostLength);
        const advance = elapsed * (pedalSpeed + 1.8 * greetWave + 3.4 * boostWave);
        pedalAngle = (pedalAngle + advance) % fullTurn;
        wheelAngle = (wheelAngle + advance * 1.65) % fullTurn;
      }
      lastFrame = paused ? null : now;
      if (greetingTime === greetingLength && boostTime === boostLength) delete canvas.dataset.hovered;
      const progress = greetingTime / greetingLength;
      const greeting = Math.sin(Math.PI * progress);
      const boostProgress = boostTime / boostLength;
      const boost = Math.sin(Math.PI * boostProgress);
      const wheelie = Math.pow(Math.max(0, boost), 1.45);
      const rendered = rider.render({
        time: rideTime,
        turn: -0.38 + pedalAngle,
        gaze: 1.02 * greeting + 0.42 * boost,
        pitch: (0.14 * Math.sin(fullTurn * progress) * greeting) + (0.20 * boost),
        yaw: defaultYaw + 0.045 * Math.sin(rideTime * 0.7) + 0.14 * greeting - 0.10 * boost,
        elevation: 0.205 - 0.035 * boost,
        surge: 0.12 * greeting + 0.24 * boost,
        wheelie,
        light: petLighting.color,
        shadowColor: petLighting.shadow,
        roadBump: 0,
        distance: wheelAngle * 0.82 / 1.02,
        atmosphere: cityAtmosphere
      });
      if (rendered && canvas.dataset.ready !== "true") canvas.dataset.ready = "true";
      if (rendered && !paused) schedule();
    }

    function syncPetVisibility() {
      stopPet();
      schedule();
    }

    visual.addEventListener("pointerenter", (event) => {
      if (!visible() || reducedMotion.matches || greetingTime < greetingLength || canvas.dataset.ready !== "true") return;
      if (event.pointerType !== "mouse" && (event.pointerType !== "pen" || event.buttons)) return;
      canvas.dataset.hovered = "true";
      greetingTime = 0;
      schedule();
    });
    visual.addEventListener("click", () => {
      if (!visible() || reducedMotion.matches || canvas.dataset.ready !== "true") return;
      canvas.dataset.hovered = "true";
      boostTime = 0;
      greetingTime = 0;
      schedule();
    });
    document.addEventListener("pelican:pet-visibility", syncPetVisibility);
    document.addEventListener("visibilitychange", syncPetVisibility);
    if (reducedMotion.addEventListener) reducedMotion.addEventListener("change", syncPetVisibility);
    new MutationObserver(syncPetVisibility).observe(pet, { attributes: true, attributeFilter: ["hidden"] });
    if ("ResizeObserver" in window) new ResizeObserver(schedule).observe(visual);
    else window.addEventListener("resize", schedule);
    canvas.addEventListener("webglcontextlost", (event) => {
      event.preventDefault();
      rider = null;
      delete canvas.dataset.ready;
      stopPet();
    });
    canvas.addEventListener("webglcontextrestored", () => {
      rider = undefined;
      schedule();
    });
    schedule();
  }

  function createScene(landscapeFactory) {
    let gl;
    try {
      gl = canvas.getContext("webgl", { alpha: true, antialias: true });
    } catch {
      return null;
    }
    if (!gl) return null;

    const vertexSource = `
      attribute vec3 position;
      attribute vec3 normal;
      uniform vec3 origin;
      uniform mat3 basis;
      uniform mat3 normalBasis;
      uniform vec3 pivot;
      uniform mat3 pose;
      uniform float surge;
      uniform mat3 camera;
      uniform vec2 fit;
      uniform vec2 viewOffset;
      uniform mediump float skyPass;
      varying vec3 surface;
      varying vec3 world;
      varying vec3 point;
      varying float depth;
      void main() {
        point = position;
        if (skyPass > 0.5) {
          gl_Position = vec4(position.x, position.z, 0.999, 1.0);
          return;
        }
        world = pivot + pose * (origin + basis * position - pivot) + vec3(surge, 0.0, 0.0);
        surface = pose * normalBasis * normal;
        vec3 view = camera * world;
        depth = view.z;
        gl_Position = vec4(view.xy * fit + viewOffset, -depth * 0.021, 1.0);
      }
    `;
    const fragmentSource = `
      precision mediump float;
      uniform vec3 color;
      uniform vec3 viewer;
      uniform vec3 sceneLight;
      uniform vec3 skyTop;
      uniform vec3 skyHorizon;
      uniform vec3 fogColor;
      uniform vec2 skyRange;
      uniform mediump float skyPass;
      uniform float shine;
      uniform float opacity;
      varying vec3 surface;
      varying vec3 world;
      varying vec3 point;
      varying float depth;
      void main() {
        if (skyPass > 0.5) {
          float grad = smoothstep(skyRange.x, skyRange.y, point.z);
          vec3 sky = mix(skyHorizon, skyTop, grad);
          float dither = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 43.741))) * 43758.55);
          gl_FragColor = vec4(sky + (dither - 0.5) * 0.008, 1.0);
          return;
        }
        float haze = 0.73 * smoothstep(1.1, 25.0, -depth);
        if (opacity < 1.0) {
          float softness = max(1.0 - dot(point.xz, point.xz), 0.0);
          float alpha = softness * softness * opacity * (1.0 - 0.85 * haze);
          gl_FragColor = vec4(mix(color, fogColor, haze * 0.82) * alpha, alpha);
          return;
        }
        vec3 n = normalize(surface);
        vec3 key = normalize(vec3(-0.62, 0.92, 0.58));
        vec3 rim = normalize(vec3(0.45, 0.68, -0.58));
        float ndl = dot(n, key);
        float diffuse = max(ndl, 0.0);
        float wrap = clamp((ndl + 0.38) / 1.38, 0.0, 1.0);
        float fill = max(dot(n, rim), 0.0);
        float hemi = 0.5 + 0.5 * n.y;
        float ground = max(-n.y, 0.0);
        float specular = pow(max(dot(n, normalize(key + viewer)), 0.0), 32.0);
        float fresnel = pow(1.0 - max(dot(n, viewer), 0.0), 2.6);
        float bounce = clamp(world.y * 0.75, 0.0, 1.0);
        vec3 ambient = mix(vec3(0.46, 0.48, 0.54), vec3(0.66, 0.70, 0.75), hemi);
        vec3 light = ambient + mix(diffuse, wrap, 0.36) * vec3(0.48, 0.45, 0.40)
          + fill * vec3(0.18, 0.22, 0.24) + ground * vec3(0.10, 0.08, 0.055) * bounce;
        vec3 rimTint = mix(vec3(0.84, 0.96, 0.97), vec3(1.0, 0.94, 0.84), hemi);
        vec3 lit = color * light + specular * shine * vec3(1.0, 0.95, 0.85)
          + fresnel * (0.11 + fill * 0.14) * rimTint;
        gl_FragColor = vec4(mix(lit * sceneLight, fogColor, haze), 1.0);
      }
    `;

    function compile(type, source) {
      const shader = gl.createShader(type);
      if (!shader) return null;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader;
      gl.deleteShader(shader);
      return null;
    }

    const vertex = compile(gl.VERTEX_SHADER, vertexSource);
    const fragment = compile(gl.FRAGMENT_SHADER, fragmentSource);
    const program = gl.createProgram();
    if (!vertex || !fragment || !program) return null;
    gl.attachShader(program, vertex);
    gl.attachShader(program, fragment);
    gl.linkProgram(program);
    gl.deleteShader(vertex);
    gl.deleteShader(fragment);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      return null;
    }
    gl.useProgram(program);

    const positionAttribute = gl.getAttribLocation(program, "position");
    const normalAttribute = gl.getAttribLocation(program, "normal");
    const uniforms = {};
    for (const name of [
      "origin", "basis", "normalBasis", "pivot", "pose", "surge", "camera", "fit", "viewOffset",
      "color", "viewer", "sceneLight", "skyPass", "skyTop", "skyHorizon", "skyRange", "fogColor", "shine", "opacity"
    ]) {
      uniforms[name] = gl.getUniformLocation(program, name);
    }
    gl.enableVertexAttribArray(positionAttribute);
    gl.enableVertexAttribArray(normalAttribute);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.clearColor(0, 0, 0, 0);

    const white = [0.995, 0.980, 0.945];
    const cream = [1.0, 0.994, 0.968];
    const pearl = [0.875, 0.915, 0.945];
    const orange = [0.975, 0.565, 0.195];
    const marigold = [0.995, 0.740, 0.310];
    const coral = [0.885, 0.345, 0.245];
    const blush = [0.985, 0.650, 0.615];
    const scarfMain = [0.910, 0.355, 0.265];
    const scarfStripe = [0.990, 0.840, 0.520];
    const leather = pet ? [0.640, 0.385, 0.215] : [0.545, 0.305, 0.155];
    const leatherDark = pet ? [0.460, 0.265, 0.145] : [0.380, 0.205, 0.105];
    const brass = [0.935, 0.775, 0.430];
    const lens = [0.640, 0.885, 0.935];
    const lampGlow = [1.0, 0.945, 0.760];
    const wicker = [0.855, 0.675, 0.410];
    const wickerTrim = [0.680, 0.485, 0.255];
    const chickYellow = [1.0, 0.865, 0.340];
    const chickCream = [1.0, 0.955, 0.740];
    const blueprint = [0.235, 0.565, 0.885];
    const windTeal = [0.560, 0.935, 0.890];
    const dark = [0.130, 0.155, 0.190];
    const rubber = pet ? [0.30, 0.35, 0.41] : [0.165, 0.185, 0.215];
    const midnight = pet ? [0.34, 0.44, 0.50] : [0.195, 0.255, 0.295];
    const blue = pet ? [0.165, 0.685, 0.640] : [0.095, 0.555, 0.520];
    const lightBlue = pet ? [0.560, 0.895, 0.855] : [0.435, 0.815, 0.775];
    const steel = pet ? [0.86, 0.91, 0.94] : [0.765, 0.815, 0.855];
    const ivory = [0.965, 0.895, 0.740];
    const eye = [0.085, 0.145, 0.220];

    function subtract(a, b) {
      return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
    }

    function cross(a, b) {
      return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    }

    function scale(a, factor) {
      return [a[0] * factor, a[1] * factor, a[2] * factor];
    }

    function normalized(a) {
      return scale(a, 1 / (Math.hypot(...a) || 1));
    }

    function midpoint(a, b) {
      return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
    }

    function mesh(vertices, indices) {
      const vertexBuffer = gl.createBuffer();
      const indexBuffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, vertexBuffer);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(vertices), gl.STATIC_DRAW);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, indexBuffer);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(indices), gl.STATIC_DRAW);
      return { vertexBuffer, indexBuffer, count: indices.length };
    }

    function grid(rows, columns, sample, normalDirection = 1) {
      const points = [];
      const vertices = [];
      const indices = [];
      for (let row = 0; row <= rows; row++) {
        points[row] = [];
        for (let column = 0; column <= columns; column++) {
          points[row][column] = sample(row / rows, column / columns * fullTurn);
        }
      }
      for (let row = 0; row <= rows; row++) {
        for (let column = 0; column <= columns; column++) {
          const nextColumn = (column + 1) % columns;
          const previousColumn = (column + columns - 1) % columns;
          const along = subtract(points[Math.min(row + 1, rows)][column], points[Math.max(0, row - 1)][column]);
          const around = subtract(points[row][nextColumn], points[row][previousColumn]);
          const normal = scale(normalized(cross(around, along)), normalDirection);
          vertices.push(...points[row][column], ...normal);
          if (row === rows || column === columns) continue;
          const first = row * (columns + 1) + column;
          const below = first + columns + 1;
          indices.push(first, below, first + 1, first + 1, below, below + 1);
        }
      }
      return mesh(vertices, indices);
    }

    const sphere = grid(20, 28, (latitude, longitude) => {
      const angle = Math.PI * (0.001 + 0.998 * latitude);
      const ring = Math.sin(angle);
      return [ring * Math.cos(longitude), Math.cos(angle), ring * Math.sin(longitude)];
    });
    const smallSphere = landscapeFactory && grid(8, 12, (latitude, longitude) => {
      const angle = Math.PI * (0.001 + 0.998 * latitude);
      const ring = Math.sin(angle);
      return [ring * Math.cos(longitude), Math.cos(angle), ring * Math.sin(longitude)];
    });
    const terrainRock = landscapeFactory && grid(6, 9, (latitude, longitude) => {
      const angle = Math.PI * (0.001 + 0.998 * latitude);
      const ridges = 1 + 0.12 * Math.sin(3 * longitude + angle) + 0.07 * Math.cos(4 * angle + longitude);
      const ring = Math.sin(angle) * ridges;
      return [ring * Math.cos(longitude), Math.cos(angle) * ridges, ring * Math.sin(longitude)];
    });
    const cylinder = grid(1, 14, (height, angle) => [Math.cos(angle), 2 * height - 1, Math.sin(angle)], -1);

    function roundedBox() {
      const vertices = [];
      const indices = [];
      const bevel = 0.11;
      const flat = 1 - bevel;
      const samples = [-1, -0.965, -flat, flat, 0.965, 1];
      const across = samples.length;
      for (let axis = 0; axis < 3; axis++) {
        for (const side of [-1, 1]) {
          const offset = vertices.length / 6;
          for (let row = 0; row < across; row++) {
            for (let column = 0; column < across; column++) {
              const corner = [0, 0, 0];
              corner[axis] = side;
              corner[(axis + 1) % 3] = samples[row];
              corner[(axis + 2) % 3] = samples[column];
              const core = corner.map((value) => Math.max(-flat, Math.min(flat, value)));
              const normal = normalized(subtract(corner, core));
              vertices.push(...core.map((value, i) => value + normal[i] * bevel), ...normal);
              if (row === across - 1 || column === across - 1) continue;
              const first = offset + row * across + column;
              indices.push(first, first + 1, first + across, first + 1, first + across + 1, first + across);
            }
          }
        }
      }
      return mesh(vertices, indices);
    }

    const terrainBox = landscapeFactory ? roundedBox() : null;

    function torus(radius, thickness, segments = 48) {
      return grid(segments, 12, (turn, angle) => {
        const ringAngle = turn * fullTurn;
        const ring = radius + thickness * Math.cos(angle);
        return [ring * Math.cos(ringAngle), ring * Math.sin(ringAngle), thickness * Math.sin(angle)];
      }, -1);
    }

    function arcTorus(radius, thickness, startAngle, endAngle, segments = 24) {
      return grid(segments, 10, (turn, angle) => {
        const ringAngle = startAngle + turn * (endAngle - startAngle);
        const ring = radius + thickness * Math.cos(angle);
        return [ring * Math.cos(ringAngle), ring * Math.sin(ringAngle), thickness * 1.45 * Math.sin(angle)];
      }, -1);
    }

    const tire = torus(0.749, 0.071);
    const rim = torus(0.690, 0.032);
    const sidewall = torus(0.733, pet ? 0.017 : 0.010);
    const fenderRear = arcTorus(0.842, 0.030, 0.35, 2.68, 22);
    const fenderFront = arcTorus(0.842, 0.030, 0.58, 2.62, 20);
    const chainring = torus(0.156, 0.032, 32);
    const shadow = mesh(
      [-1, 0, -1, 0, 1, 0, 1, 0, -1, 0, 1, 0, -1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0],
      [0, 1, 2, 1, 3, 2]
    );

    function profileMesh(sections, sampler, normalDirection) {
      return grid((sections.length - 1) * 5, 24, (progress, angle) => {
        const segment = progress * (sections.length - 1);
        const index = Math.min(Math.floor(segment), sections.length - 2);
        const t = segment - index;
        const before = sections[Math.max(0, index - 1)];
        const current = sections[index];
        const next = sections[index + 1];
        const after = sections[Math.min(sections.length - 1, index + 2)];
        const section = current.map((value, axis) => {
          const difference = next[axis] - value;
          const fromSlope = (next[axis] - before[axis]) / 2;
          const toSlope = (after[axis] - value) / 2;
          return value + t * (fromSlope + t * (3 * difference - 2 * fromSlope - toSlope
            + t * (-2 * difference + fromSlope + toSlope)));
        });
        return sampler(section, angle);
      }, normalDirection);
    }

    // author:AI_orion The bill uses separate profiles for the upper bill and the deep throat pouch.
    const upperBill = profileMesh([
      [1.11, 3.518, 0.226, 0.054, 0.024],
      [1.32, 3.498, 0.233, 0.105, 0.032],
      [1.64, 3.475, 0.206, 0.077, 0.027],
      [2.01, 3.444, 0.149, 0.063, 0.023],
      [2.32, 3.419, 0.093, 0.048, 0.024],
      [2.43, 3.389, 0.039, 0.038, 0.032],
      [2.45, 3.365, 0.002, 0.004, 0.004]
    ], ([x, y, width, top, bottom], angle) => {
      const vertical = Math.cos(angle);
      return [x, y + vertical * (vertical >= 0 ? top : bottom), width * Math.sin(angle)];
    });
    const billPouch = profileMesh([
      [0.99, 3.421, 0.112, 0.052],
      [1.19, 3.415, 0.213, 0.285],
      [1.43, 3.425, 0.218, 0.342],
      [1.72, 3.408, 0.183, 0.255],
      [2.04, 3.386, 0.128, 0.148],
      [2.31, 3.367, 0.070, 0.062],
      [2.43, 3.356, 0.002, 0.003]
    ], ([x, y, width, depth], angle) => {
      const vertical = Math.cos(angle);
      return [x, y + vertical * (vertical >= 0 ? 0.064 : depth), width * Math.sin(angle)];
    });
    const neck = profileMesh([
      [0.015, 2.525, 0.433, 0.347],
      [0.254, 2.725, 0.391, 0.316],
      [0.391, 2.974, 0.273, 0.233],
      [0.488, 3.201, 0.222, 0.192],
      [0.634, 3.436, 0.250, 0.242],
      [0.773, 3.596, 0.210, 0.213],
      [0.813, 3.724, 0.052, 0.054]
    ], ([x, y, depth, width], angle) => [x + depth * Math.cos(angle), y, width * Math.sin(angle)], -1);

    let boundMesh;
    const unitScale = [1, 1, 1];
    const unitX = [1, 0, 0];
    const unitY = [0, 1, 0];
    const unitZ = [0, 0, 1];
    function shape(geometry, center, size, color, shine = 0.1, xAxis = unitX, yAxis = unitY, zAxis = unitZ, opacity = 1) {
      if (boundMesh !== geometry) {
        gl.bindBuffer(gl.ARRAY_BUFFER, geometry.vertexBuffer);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, geometry.indexBuffer);
        gl.vertexAttribPointer(positionAttribute, 3, gl.FLOAT, false, 24, 0);
        gl.vertexAttribPointer(normalAttribute, 3, gl.FLOAT, false, 24, 12);
        boundMesh = geometry;
      }
      gl.uniform3fv(uniforms.origin, center);
      gl.uniformMatrix3fv(uniforms.basis, false, [
        ...scale(xAxis, size[0]), ...scale(yAxis, size[1]), ...scale(zAxis, size[2])
      ]);
      gl.uniformMatrix3fv(uniforms.normalBasis, false, [
        ...scale(xAxis, 1 / size[0]), ...scale(yAxis, 1 / size[1]), ...scale(zAxis, 1 / size[2])
      ]);
      gl.uniform3fv(uniforms.color, color);
      gl.uniform1f(uniforms.shine, shine);
      gl.uniform1f(uniforms.opacity, opacity);
      gl.drawElements(gl.TRIANGLES, geometry.count, gl.UNSIGNED_SHORT, 0);
    }

    function oval(center, size, color, angle = 0, shine = 0.1) {
      const cosine = Math.cos(angle);
      const sine = Math.sin(angle);
      shape(sphere, center, size, color, shine, [cosine, sine, 0], [-sine, cosine, 0]);
    }

    function link(geometry, from, to, width, depth, color, shine) {
      const direction = subtract(to, from);
      const yAxis = normalized(direction);
      const up = Math.abs(yAxis[2]) > 0.9 ? unitX : unitZ;
      const xAxis = normalized(cross(yAxis, up));
      const zAxis = cross(xAxis, yAxis);
      shape(geometry, midpoint(from, to), [width, Math.hypot(...direction) / 2, depth], color, shine, xAxis, yAxis, zAxis);
    }

    function tube(from, to, radius, color, shine = 0.16) {
      link(cylinder, from, to, radius, radius, color, shine);
    }

    function feather(from, to, width, depth, color) {
      link(sphere, from, to, width, depth, color, 0.06);
    }

    const axleY = 0.82;
    const rearAxle = [-1.51, axleY, 0];
    const frontAxle = [1.48, axleY, 0];
    const crank = [-0.16, 1.025, 0];
    const saddle = [-0.63, 1.985, 0];
    const headTubeTop = [0.98, 1.90, 0];
    const headTubeBottom = [1.10, 1.61, 0];
    const gripX = 1.05;
    const gripY = 2.17;

    function wheel(axle, turn) {
      const [x, y] = axle;
      shape(tire, axle, unitScale, rubber, 0.09);
      shape(rim, axle, [1, 1, 1.33], midnight, 0.23);
      for (const side of [-1, 1]) {
        shape(sidewall, [x, y, side * 0.066], unitScale, ivory, 0.12);
        for (let spoke = 0; spoke < 10; spoke++) {
          const angle = turn + spoke * fullTurn / 10 + side * 0.16;
          const end = [x + 0.676 * Math.cos(angle), y + 0.676 * Math.sin(angle), side * 0.012];
          const start = [x + 0.058 * Math.cos(angle + 1.07), y + 0.058 * Math.sin(angle + 1.07), side * 0.1];
          tube(start, end, pet ? 0.012 : 0.009, steel, 0.16);
        }
      }
      tube([x, y, -0.15], [x, y, 0.15], 0.071, midnight);
      oval([x, y, 0.152], [0.064, 0.064, 0.027], lightBlue, 0, 0.24);
    }

    function multiplyMat3(a, b) {
      return [
        a[0] * b[0] + a[3] * b[1] + a[6] * b[2], a[1] * b[0] + a[4] * b[1] + a[7] * b[2], a[2] * b[0] + a[5] * b[1] + a[8] * b[2],
        a[0] * b[3] + a[3] * b[4] + a[6] * b[5], a[1] * b[3] + a[4] * b[4] + a[7] * b[5], a[2] * b[3] + a[5] * b[4] + a[8] * b[5],
        a[0] * b[6] + a[3] * b[7] + a[6] * b[8], a[1] * b[6] + a[4] * b[7] + a[7] * b[8], a[2] * b[6] + a[5] * b[7] + a[8] * b[8]
      ];
    }

    function applyMat3(m, v) {
      return [
        m[0] * v[0] + m[3] * v[1] + m[6] * v[2],
        m[1] * v[0] + m[4] * v[1] + m[7] * v[2],
        m[2] * v[0] + m[5] * v[1] + m[8] * v[2]
      ];
    }

    function bicycle(turn, time, bob, wheelie = 0) {
      wheel(rearAxle, turn);
      wheel(frontAxle, turn + 0.18);

      // 复古弧形金属挡泥板
      shape(fenderRear, rearAxle, unitScale, blue, 0.34);
      shape(fenderFront, frontAxle, unitScale, blue, 0.34);
      oval([rearAxle[0] - 0.755, axleY + 0.375, 0], [0.038, 0.038, 0.044], brass, 0, 0.42);

      const seatJoint = [-0.57, 1.817, 0];
      tube(crank, seatJoint, 0.075, blue, 0.28);
      tube(seatJoint, headTubeTop, 0.077, blue, 0.28);
      tube(crank, headTubeBottom, 0.096, blue, 0.28);
      tube(headTubeBottom, headTubeTop, 0.092, blue, 0.30);
      oval(headTubeTop, [0.092, 0.081, 0.092], brass, 0, 0.42);
      oval(crank, [0.106, 0.106, 0.105], blue, 0.26);
      // 车架下管双色复古涂装条 + 精致骑行水壶
      tube([0.14, 1.23, 0.082], [0.68, 1.47, 0.082], 0.022, lightBlue, 0.32);
      tube([0.14, 1.23, -0.082], [0.68, 1.47, -0.082], 0.022, lightBlue, 0.32);
      tube([0.33, 1.44, 0], [0.56, 1.545, 0], 0.074, cream, 0.22);
      tube([0.56, 1.545, 0], [0.635, 1.58, 0], 0.056, lightBlue, 0.25);
      oval([0.655, 1.59, 0], [0.028, 0.028, 0.028], brass, 0, 0.4);
      tube(seatJoint, saddle, 0.044, steel, 0.34);
      // 复古焦糖棕皮质车座
      oval(saddle, [0.262, 0.068, 0.165], leather, -0.044, 0.24);
      oval([-0.60, 2.005, 0], [0.162, 0.038, 0.148], leatherDark, -0.04, 0.18);
      for (const side of [-1, 1]) {
        const z = side * 0.13;
        const rear = [rearAxle[0], axleY, z];
        const front = [frontAxle[0], axleY, z];
        const forkBend = [1.279, 1.15, z];
        tube(rear, [-0.57, 1.817, side * 0.046], 0.037, blue, 0.26);
        tube(rear, [crank[0], crank[1], side * 0.101], 0.036, blue, 0.26);
        tube([1.104, headTubeBottom[1], side * 0.076], forkBend, 0.055, blue, 0.28);
        oval(forkBend, [0.055, 0.055, 0.055], blue, 0.28);
        tube(forkBend, front, 0.055, blue, 0.28);
        oval(front, [0.068, 0.064, 0.037], brass, 0, 0.42);
        tube([0.969, 2.101, 0], [gripX, gripY, side * 0.41], 0.039, steel, 0.35);
        // 复古焦糖棕皮质把套
        tube([gripX, gripY, side * 0.28], [gripX, gripY, side * 0.48], 0.060, leather, 0.22);
        oval([gripX, gripY, side * 0.48], [0.060, 0.059, 0.024], brass, 0, 0.45);
        // 车篮金属支架
        tube([1.08, 1.78, side * 0.11], [1.46, 1.86, side * 0.18], 0.017, steel, 0.35);
      }
      tube(headTubeTop, [0.969, 2.101, 0], 0.047, steel, 0.35);
      // 复古香槟金车铃
      oval([1.105, 2.125, 0.172], [0.078, 0.046, 0.072], brass, 0, 0.52);

      // 复古手工藤编前车篮 + 蓝图卷轴 + 呆萌小雏鸟副驾驶
      const basketX = 1.48;
      const basketY = 1.98;
      oval([basketX, basketY - 0.09, 0], [0.22, 0.11, 0.24], wickerTrim, 0, 0.12);
      tube([basketX, basketY - 0.10, 0], [basketX + 0.03, basketY + 0.11, 0], 0.225, wicker, 0.10);
      oval([basketX + 0.03, basketY + 0.11, 0], [0.245, 0.036, 0.255], wickerTrim, -0.06, 0.16);
      oval([basketX + 0.015, basketY, 0], [0.235, 0.022, 0.245], wickerTrim, -0.04, 0.12);

      // 蓝图卷轴（研发平台专属小彩蛋）
      tube([basketX - 0.07, basketY + 0.02, -0.11], [basketX - 0.18, basketY + 0.36, -0.16], 0.048, blueprint, 0.16);
      oval([basketX - 0.18, basketY + 0.36, -0.16], [0.045, 0.022, 0.045], cream, 0.32, 0.12);
      oval([basketX - 0.13, basketY + 0.20, -0.138], [0.056, 0.024, 0.056], scarfMain, 0.32, 0.14);

      // 车篮小雏鸟副驾驶（随路面颠簸，翘头时兴奋起跳扑扇小翅膀！）
      const hop = Math.abs(Math.sin(time * (5.5 + wheelie * 9))) * (0.04 + wheelie * 0.18) + bob * 1.1;
      const chickX = basketX + 0.05;
      const chickY = basketY + 0.22 + hop;
      const chickZ = 0.055;
      const flap = Math.sin(time * (14 + wheelie * 18)) * (0.045 + wheelie * 0.11);
      oval([chickX, chickY, chickZ], [0.155, 0.165, 0.155], chickYellow, 0.08, 0.14);
      oval([chickX + 0.02, chickY - 0.03, chickZ], [0.115, 0.105, 0.135], chickCream, 0.08, 0.10);
      // 小呆毛
      feather([chickX - 0.02, chickY + 0.15, chickZ], [chickX - 0.11, chickY + 0.26 + flap * 0.3, chickZ], 0.028, 0.024, chickYellow);
      feather([chickX + 0.02, chickY + 0.15, chickZ], [chickX - 0.03, chickY + 0.27 - flap * 0.2, chickZ], 0.024, 0.020, marigold);
      // 小翅膀
      for (const side of [-1, 1]) {
        feather(
          [chickX - 0.01, chickY + 0.01, chickZ + side * 0.13],
          [chickX - 0.08, chickY + 0.02 + flap * side + wheelie * 0.12, chickZ + side * 0.24],
          0.045, 0.028, chickYellow
        );
        // 黑豆眼 + 亮星高光 + 腮红
        oval([chickX + 0.118, chickY + 0.045, chickZ + side * 0.072], [0.026, 0.030, 0.022], eye, 0, 0.35);
        oval([chickX + 0.132, chickY + 0.056, chickZ + side * 0.078], [0.010, 0.012, 0.008], cream, 0, 0.45);
        oval([chickX + 0.098, chickY + 0.006, chickZ + side * 0.102], [0.030, 0.018, 0.014], blush, 0, 0.04);
      }
      // 小橙喙
      oval([chickX + 0.165, chickY + 0.022, chickZ], [0.055, 0.030, 0.038], orange, -0.08, 0.25);

      // 复古圆润车头灯（挂在车篮前下方）
      tube([1.56, 1.84, 0], [1.70, 1.84, 0], 0.020, steel, 0.35);
      oval([1.74, 1.84, 0], [0.095, 0.080, 0.080], steel, 0.04, 0.48);
      oval([1.81, 1.845, 0], [0.042, 0.072, 0.072], brass, 0.04, 0.52);
      oval([1.832, 1.847, 0], [0.024, 0.058, 0.058], lampGlow, 0.04, 0.72);
      // 复古尾灯
      oval([-1.02, 1.896, 0], [0.068, 0.058, 0.068], coral, 0, 0.38);
      tube([-0.46, 2.028, 0], [-1.015, 1.907, 0], 0.025, steel, 0.32);

      shape(chainring, [crank[0], crank[1], 0.184], unitScale, brass, 0.42);
      oval([rearAxle[0], axleY, 0.176], [0.077, 0.077, 0.032], brass, 0, 0.4);
      tube([-1.502, 0.901, 0.185], [-0.167, 1.183, 0.185], 0.015, midnight);
      tube([-1.502, 0.742, 0.185], [-0.167, 0.867, 0.185], 0.015, midnight);
    }

    function leg(side, turn, bob) {
      const phase = turn + (side < 0 ? Math.PI : 0);
      const pedal = [crank[0] + 0.28 * Math.cos(phase), crank[1] - 0.28 * Math.sin(phase), side * 0.34];
      const crankEnd = [pedal[0], pedal[1], side * 0.22];
      const knee = [0.15 + 0.102 * Math.cos(phase), 1.604 - 0.115 * Math.sin(phase) + bob / 2, side * 0.32];
      const hip = [-0.55, 2.095 + bob, side * 0.31];
      const ankle = [pedal[0] - 0.081, pedal[1] + 0.103, side * 0.35];
      tube([crank[0], crank[1], side * 0.19], crankEnd, 0.043, steel);
      oval(crankEnd, [0.053, 0.049, 0.039], midnight);
      tube(crankEnd, pedal, 0.028, steel);
      oval(pedal, [0.147, 0.043, 0.082], dark, 0, 0.08);
      tube(hip, knee, 0.072, orange, 0.08);
      tube(knee, ankle, 0.049, marigold, 0.09);
      oval(knee, [0.074, 0.076, 0.071], orange);
      oval([pedal[0] + 0.018, pedal[1] + 0.086, pedal[2]], [0.162, 0.061, 0.105], orange, -0.08, 0.14);
      oval([pedal[0] + 0.128, pedal[1] + 0.072, pedal[2] + 0.029], [0.085, 0.038, 0.066], marigold);
    }

    function wing(side, bob) {
      const z = side * 0.38;
      feather([-1.275, 2.374 + bob, z * 0.735], [0.255, 2.64 + bob, z], 0.30, 0.19, pearl);
      oval([-0.50, 2.484 + bob, z * 1.14], [0.58, 0.26, 0.168], cream, 0.175);
      const shoulder = [-0.255, 2.615 + bob, z * 1.24];
      const elbow = [0.424, 2.425 + bob / 2, z * 1.39];
      const wrist = [gripX + 0.06, gripY + 0.073, side * 0.39];
      feather([shoulder[0] - 0.19, shoulder[1] + 0.036, shoulder[2]], elbow, 0.204, 0.143, white);
      feather([elbow[0] - 0.18, elbow[1] + 0.073, elbow[2]], wrist, 0.132, 0.099, cream);
      oval([0.983, gripY + 0.085, side * 0.391], [0.175, 0.091, 0.105], white, -0.15);
      for (let index = 0; index < 4; index++) {
        const offset = index * 0.107;
        feather([-0.23, 2.44 + bob + offset * 0.37, z * 1.494],
          [-1.1 + offset * 0.34, 2.28 + bob + offset, z * 1.205], 0.058, 0.065, index % 2 ? white : pearl);
      }
    }

    function pelican(time, bob, gaze, pitch, surgeAmount = 0, bikePose = neutralPose, bikePivot = rearAxle) {
      const billOrigin = [0, bob * 1.33, 0];
      const blinkClock = (time + 1.7) % 5.4;
      const eyeHeight = blinkClock < 0.17 ? 0.13 + 0.87 * Math.abs(2 * blinkClock / 0.17 - 1) : 1;
      for (let index = 0; index < 5; index++) {
        const z = (index - 2) * 0.11;
        feather([-0.53, 2.425 + bob, z],
          [-1.704 + Math.abs(z) * 0.82, 2.58 + bob + z * 0.20, z * 1.41], 0.103, 0.101, index % 2 ? white : pearl);
      }
      oval([-0.464, 2.414 + bob, 0], [0.866, 0.485, 0.48], white, 0.178);
      oval([0.058, 2.486 + bob, 0], [0.49, 0.418, 0.411], cream, 0.38);
      shape(neck, [0, bob, 0], unitScale, cream, 0.075);

      // 凌空飘逸的复古珊瑚红围巾（完全悬空在背羽之上，随速度优雅起舞）
      const windAmp = 0.095 + surgeAmount * 0.22;
      const windPhase = time * (7.2 + surgeAmount * 7.0);
      oval([0.41, 2.98 + bob, 0], [0.275, 0.118, 0.255], scarfMain, -0.28, 0.10);
      oval([0.44, 3.00 + bob, 0], [0.240, 0.058, 0.232], scarfStripe, -0.28, 0.08);
      for (const tail of [
        { z: 0.145, phase: 0, len: 1.05, lift: 0.26, width: 0.074, color: scarfMain },
        { z: -0.115, phase: 1.45, len: 0.82, lift: 0.16, width: 0.060, color: scarfStripe }
      ]) {
        const p0 = [0.24, 2.98 + bob, tail.z];
        const p1 = [-0.14, 3.10 + bob + tail.lift * 0.45 + Math.sin(windPhase + tail.phase) * windAmp * 0.8, tail.z * 1.18];
        const p2 = [
          -0.14 - tail.len * 0.52,
          3.14 + bob + tail.lift * 0.85 + Math.sin(windPhase - 1.15 + tail.phase) * windAmp * 1.45,
          tail.z * 1.32 + Math.cos(windPhase + tail.phase) * 0.055
        ];
        const p3 = [
          -0.14 - tail.len,
          3.16 + bob + tail.lift + Math.sin(windPhase - 2.25 + tail.phase) * windAmp * 2.0,
          tail.z * 1.44 + Math.cos(windPhase - 0.9 + tail.phase) * 0.075
        ];
        feather(p0, p1, tail.width, tail.width * 0.42, tail.color);
        feather(p1, p2, tail.width * 0.90, tail.width * 0.38, tail.color);
        feather(p2, p3, tail.width * 0.68, tail.width * 0.32, tail.color);
      }

      // author:AI_orion Rotate the head from its attachment at the upper neck (composed with bike wheelie pose).
      const turnX = Math.cos(gaze);
      const turnZ = Math.sin(gaze);
      const tiltX = Math.cos(pitch);
      const tiltY = Math.sin(pitch);
      const headLocalPose = [
        turnX * tiltX, tiltY, turnZ * tiltX,
        -turnX * tiltY, tiltX, -turnZ * tiltY,
        -turnZ, 0, turnX
      ];
      const headPivotLocal = [0.77, 3.51 + bob, 0];
      const headPivotWorld = [
        bikePivot[0] + applyMat3(bikePose, subtract(headPivotLocal, bikePivot))[0],
        bikePivot[1] + applyMat3(bikePose, subtract(headPivotLocal, bikePivot))[1],
        bikePivot[2] + applyMat3(bikePose, subtract(headPivotLocal, bikePivot))[2]
      ];
      const composedPose = multiplyMat3(bikePose, headLocalPose);
      const headOriginShift = subtract(headPivotWorld, headPivotLocal);
      const headBillOrigin = [headOriginShift[0], bob * 1.33 + headOriginShift[1], headOriginShift[2]];
      gl.uniform3f(uniforms.pivot, headPivotWorld[0], headPivotWorld[1], headPivotWorld[2]);
      gl.uniformMatrix3fv(uniforms.pose, false, composedPose);
      oval([0.893 + headOriginShift[0], 3.634 + headBillOrigin[1], headOriginShift[2]], [0.363, 0.304, 0.304], cream, -0.274, 0.09);

      const crestFlutter = Math.sin(time * 7.2) * (0.015 + surgeAmount * 0.04);
      feather([0.904 + headOriginShift[0], 3.795 + headBillOrigin[1], -0.027 + headOriginShift[2]], [0.437 + headOriginShift[0], 3.990 + headBillOrigin[1] + crestFlutter, -0.093 + headOriginShift[2]], 0.09, 0.094, pearl);
      feather([0.934 + headOriginShift[0], 3.801 + headBillOrigin[1], 0.016 + headOriginShift[2]], [0.563 + headOriginShift[0], 4.063 + headBillOrigin[1] - crestFlutter * 0.7, 0.002 + headOriginShift[2]], 0.072, 0.07, cream);
      feather([0.822 + headOriginShift[0], 3.766 + headBillOrigin[1], 0.103 + headOriginShift[2]], [0.453 + headOriginShift[0], 3.904 + headBillOrigin[1] + crestFlutter * 0.8, 0.14 + headOriginShift[2]], 0.056, 0.072, white);

      // 复古飞行员骑行护目镜（架在额头羽冠前）
      oval([0.855 + headOriginShift[0], 3.795 + headBillOrigin[1], headOriginShift[2]], [0.308, 0.054, 0.285], leatherDark, -0.32, 0.16);
      for (const side of [-1, 1]) {
        const gz = side * 0.135 + headOriginShift[2];
        oval([1.075 + headOriginShift[0], 3.868 + headBillOrigin[1], gz], [0.068, 0.088, 0.088], brass, -0.22, 0.55);
        oval([1.102 + headOriginShift[0], 3.876 + headBillOrigin[1], side * 0.138 + headOriginShift[2]], [0.042, 0.068, 0.068], lens, -0.22, 0.72);
        oval([1.124 + headOriginShift[0], 3.902 + headBillOrigin[1], side * 0.142 + headOriginShift[2]], [0.016, 0.022, 0.022], cream, 0, 0.65);
      }
      tube([1.085 + headOriginShift[0], 3.872 + headBillOrigin[1], -0.065 + headOriginShift[2]], [1.085 + headOriginShift[0], 3.872 + headBillOrigin[1], 0.065 + headOriginShift[2]], 0.018, leather, 0.22);

      shape(billPouch, headBillOrigin, unitScale, orange, 0.18);
      shape(upperBill, headBillOrigin, unitScale, marigold, 0.28);
      for (const side of [-1, 1]) {
        const z = side * 0.283;
        const y = 3.696 + headBillOrigin[1];
        oval([1.021 + headOriginShift[0], y, z * 0.969 + headOriginShift[2]], [0.131, 0.135, 0.052], ivory, -0.20, 0.10);
        oval([1.035 + headOriginShift[0], y, z * 1.063 + headOriginShift[2]], [0.095, 0.106 * eyeHeight, 0.044], eye, -0.20, 0.28);
        oval([1.065 + headOriginShift[0], y + 0.034 * eyeHeight, z * 1.188 + headOriginShift[2]], [0.028, 0.033 * eyeHeight, 0.013], cream, 0, 0.42);
        oval([1.011 + headOriginShift[0], y - 0.034 * eyeHeight, z * 1.188 + headOriginShift[2]], [0.013, 0.015 * eyeHeight, 0.007], lightBlue);
        oval([0.992 + headOriginShift[0], y + 0.139, z * 0.858 + headOriginShift[2]], [0.107, 0.031, 0.039], pearl, 0.18);
        // 淡淡珊瑚粉腮红
        oval([0.962 + headOriginShift[0], y - 0.115, z * 0.995 + headOriginShift[2]], [0.088, 0.048, 0.026], blush, -0.12, 0.04);
        oval([1.375 + headOriginShift[0], 3.526 + headBillOrigin[1], side * 0.226 + headOriginShift[2]], [0.042, 0.015, 0.012], coral, -0.23);
        const seam = [
          [1.151, 3.468, 0.211], [1.333, 3.469, 0.229], [1.640, 3.45, 0.205],
          [2.007, 3.422, 0.147], [2.318, 3.399, 0.089], [2.43, 3.37, 0.037]
        ].map(([x, seamY, seamZ]) => [x + headOriginShift[0], seamY + headBillOrigin[1], seamZ * side + headOriginShift[2]]);
        for (let index = 1; index < seam.length; index++) {
          tube(seam[index - 1], seam[index], 0.009, coral, 0.04);
        }
      }
    }

    function windAndGlow(time, surgeAmount, wheelie, isNight) {
      // 1. 车后方动态破风气流与暖金星粒
      const speed = 1.65 + surgeAmount * 3.5 + wheelie * 2.4;
      for (let i = 0; i < 6; i++) {
        const phase = (time * speed + i * 0.37) % 1;
        const fade = Math.sin(Math.PI * phase);
        const x = -1.35 - phase * 1.95;
        const y = 0.85 + (i % 3) * 0.72 + Math.sin(time * 4 + i * 2.1) * 0.14;
        const z = (i % 2 ? 0.36 : -0.34) + Math.cos(time * 3 + i) * 0.08;
        const len = (0.14 + surgeAmount * 0.22 + wheelie * 0.18) * fade;
        const thick = (i % 2 === 0 ? 0.022 : 0.032) * fade;
        const tone = i % 3 === 0 ? windTeal : (i % 3 === 1 ? lampGlow : cream);
        if (fade > 0.06) {
          oval([x, y, z], [len, thick, thick], tone, 0, 0.55);
        }
      }
      // 2. 车头灯柔和锥形光晕（暗色侧栏与夜景下格外迷人）
      const beamStrength = (pet ? 0.28 : (isNight ? 0.36 : 0.14)) + wheelie * 0.16;
      gl.depthMask(false);
      for (let step = 0; step < 3; step++) {
        const dist = 0.34 + step * 0.34;
        const spread = 0.22 + step * 0.16;
        const alpha = beamStrength * (1 - step * 0.28);
        shape(shadow, [1.88 + dist, 1.82 - step * 0.05, 0], [spread * 1.35, 1, spread], lampGlow, 0,
          [0, 1, 0], [-1, 0, 0], unitZ, alpha);
      }
      gl.depthMask(true);
    }

    const neutralPose = [1, 0, 0, 0, 1, 0, 0, 0, 1];

    function groundShape(geometry, center, size, color, rotation = [0, 0, 0]) {
      const [pitch, yaw, roll] = rotation;
      const sinX = Math.sin(pitch);
      const cosX = Math.cos(pitch);
      const sinY = Math.sin(yaw);
      const cosY = Math.cos(yaw);
      const sinZ = Math.sin(roll);
      const cosZ = Math.cos(roll);
      shape(geometry, center, size, color, 0.035, [
        cosY * cosZ + sinX * sinY * sinZ, cosX * sinZ, -sinY * cosZ + sinX * cosY * sinZ
      ], [
        -cosY * sinZ + sinX * sinY * cosZ, cosX * cosZ, sinY * sinZ + sinX * cosY * cosZ
      ], [
        cosX * sinY, -sinX, cosX * cosY
      ]);
    }

    const sceneryShadows = [];
    const landscape = landscapeFactory?.({
      oval: (center, size, color, rotation) => groundShape(smallSphere, center, size, color, rotation),
      box: (center, size, color, rotation) => groundShape(terrainBox, center, size, color, rotation),
      rock: (center, size, color, rotation) => groundShape(terrainRock, center, size, color, rotation),
      tube,
      shadow: (center, size, color, opacity = 0.28) => sceneryShadows.push({ center, size, color, opacity })
    });

    function current(distance) {
      const atmosphere = landscape?.current(distance);
      return typeof atmosphere === "string" ? { ...cityAtmosphere, id: atmosphere } : (atmosphere || cityAtmosphere);
    }

    function render({ time, turn, gaze, pitch, yaw, elevation, surge, wheelie = 0, light, shadowColor, roadBump, distance, atmosphere }) {
      const width = canvas.clientWidth;
      const height = canvas.clientHeight;
      if (!width || !height || gl.isContextLost()) return false;
      const pixelRatio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(4_000_000 / (width * height)));
      const pixelWidth = Math.round(width * pixelRatio);
      const pixelHeight = Math.round(height * pixelRatio);
      if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
        canvas.width = pixelWidth;
        canvas.height = pixelHeight;
      }
      gl.viewport(0, 0, pixelWidth, pixelHeight);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

      const x = Math.sin(yaw);
      const z = Math.cos(yaw);
      const up = Math.sin(elevation);
      const forward = Math.cos(elevation);
      const marker = visual.getBoundingClientRect();
      const bounds = canvas.getBoundingClientRect();
      const fit = modelScale(marker.width, marker.height);
      if (!fit) return false;
      const markerX = marker.left - bounds.left + marker.width / 2;
      const markerY = marker.top - bounds.top + marker.height / 2;
      const groundY = markerY + 1.88 * fit;
      gl.uniform2f(uniforms.fit, 2 * fit / width, 2 * fit / height);
      gl.uniform2f(uniforms.viewOffset, 2 * (markerX - 0.08 * fit) / width - 1, 1 - 2 * groundY / height);
      gl.uniformMatrix3fv(uniforms.camera, false, [
        z, -x * up, x * forward,
        0, forward, up,
        -x, -z * up, z * forward
      ]);
      gl.uniform3f(uniforms.viewer, x * forward, up, z * forward);
      gl.uniform3fv(uniforms.sceneLight, light);
      gl.uniformMatrix3fv(uniforms.pose, false, neutralPose);
      gl.uniform3fv(uniforms.fogColor, atmosphere.fog || cityAtmosphere.fog);

      if (landscape) {
        gl.uniform1f(uniforms.surge, 0);
        const [top, horizon] = atmosphere.sky || cityAtmosphere.sky;
        gl.uniform3fv(uniforms.skyTop, top);
        gl.uniform3fv(uniforms.skyHorizon, horizon);
        const skyBottom = 1 - 2 * (groundY - 1.5 * fit) / height;
        gl.uniform2f(uniforms.skyRange, skyBottom, Math.max(0.69, skyBottom + 0.41));
        gl.depthMask(false);
        gl.uniform1f(uniforms.skyPass, 1);
        shape(shadow, [0, 0, 0], unitScale, white);
        gl.uniform1f(uniforms.skyPass, 0);
        gl.depthMask(true);
        landscape.render({ distance, width: width / fit, yaw, mobile: mobileLayout.matches });
        gl.depthMask(false);
        for (const { center, size, color, opacity } of sceneryShadows) {
          shape(shadow, center, [size[0], 1, size[2]], color, 0, unitX, unitY, unitZ, opacity);
        }
        sceneryShadows.length = 0;
      }

      gl.uniform1f(uniforms.surge, surge);
      const bob = 0.027 * Math.sin(2 * turn) + 0.019 * Math.cos(turn) + roadBump;
      gl.depthMask(false);
      shape(shadow, [0.23, 0.012, -0.2], [2.82, 1, 1.33], shadowColor, 0, unitX, unitY, unitZ, 0.32 * (1 - wheelie * 0.25));
      for (const [axleX] of [rearAxle, frontAxle]) {
        const liftFade = axleX > 0 ? (1 - wheelie * 0.72) : 1;
        shape(shadow, [axleX, 0.015, 0], [0.48, 1, 0.57], shadowColor, 0, unitX, unitY, unitZ, 0.42 * liftFade);
      }
      gl.depthMask(true);

      // 整车单轮翘头 + 轻微踩踏压弯律动
      const wheelieAngle = wheelie * 0.26 + Math.sin(turn) * 0.018;
      const swayAngle = Math.sin(turn) * 0.032;
      const cw = Math.cos(wheelieAngle);
      const sw = Math.sin(wheelieAngle);
      const cr = Math.cos(swayAngle);
      const sr = Math.sin(swayAngle);
      const pitchMat = [cw, sw, 0, -sw, cw, 0, 0, 0, 1];
      const rollMat = [1, 0, 0, 0, cr, sr, 0, -sr, cr];
      const bikePose = multiplyMat3(pitchMat, rollMat);
      gl.uniform3f(uniforms.pivot, rearAxle[0], rearAxle[1], rearAxle[2]);
      gl.uniformMatrix3fv(uniforms.pose, false, bikePose);

      const traveled = distance * (landscape?.travelSpeed ?? 1.02) + surge;
      bicycle((0.62 - traveled / axleY) % fullTurn, time, bob, wheelie);
      leg(-1, turn, bob);
      wing(-1, bob);
      pelican(time, bob, gaze, pitch, surge + wheelie * 0.4, bikePose, rearAxle);
      gl.uniform3f(uniforms.pivot, rearAxle[0], rearAxle[1], rearAxle[2]);
      gl.uniformMatrix3fv(uniforms.pose, false, bikePose);
      leg(1, turn, bob);
      wing(1, bob);
      windAndGlow(time, surge, wheelie, atmosphere.id === "night");
      gl.uniformMatrix3fv(uniforms.pose, false, neutralPose);
      return true;
    }

    return { current, render };
  }
})();
