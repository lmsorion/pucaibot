(() => {
  "use strict";

  const chapterLength = 7;
  const travelSpeed = 1.02;
  const chapterWidth = chapterLength * travelSpeed;
  const roadside = -1.46;
  const roadHalfWidth = 1.45;

  function color(value) {
    return [((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255];
  }

  function mix(a, b, ratio) {
    return a.map((component, index) => component + (b[index] - component) * ratio);
  }

  function random(seed) {
    const value = Math.sin(seed * 19.167 + 0.73) * 43758.5453;
    return value - Math.floor(value);
  }

  const themes = [
    {
      id: "city",
      sky: [color(0xb6d6e1), color(0xece8cd)],
      fog: color(0xd4dfd8),
      road: color(0xb4a395),
      curb: color(0xe5d1b6),
      terrain: color(0xa8aea0)
    },
    {
      id: "beach",
      sky: [color(0x91d6d9), color(0xf3ead1)],
      fog: color(0xcbe5df),
      road: color(0xe0ba90),
      curb: color(0xf2d7ac),
      terrain: color(0xefd5ae)
    },
    {
      id: "desert",
      sky: [color(0xeab6a4), color(0xffddab)],
      fog: color(0xebc4ad),
      road: color(0xc08a73),
      curb: color(0xe3ae8b),
      terrain: color(0xdd9e7e)
    },
    {
      id: "night",
      sky: [color(0x243560), color(0x8c89ad)],
      fog: color(0x777ba5),
      road: color(0x706d84),
      curb: color(0xaca6c0),
      terrain: color(0x676a89)
    },
    {
      id: "snow",
      sky: [color(0xa4bed7), color(0xeef0e7)],
      fog: color(0xd9e5ec),
      road: color(0xb0c5cb),
      curb: color(0xecf2ed),
      terrain: color(0xe1eced)
    }
  ];

  const ivory = color(0xffedd2);
  const snowWhite = color(0xecf4f1);
  const cedar = color(0x866c65);
  const bark = color(0x9b755e);
  const sage = color(0x83a795);
  const green = color(0x608c83);
  const mutedGreen = color(0x769a8c);
  const dustyBlue = color(0x7d98a1);
  const blueGlass = color(0x65858d);
  const lightGlass = color(0xa5c3c5);
  const almond = color(0xe3b89c);
  const apricot = color(0xd79277);
  const darkRed = color(0xab6c63);
  const trackShadow = color(0x3c3b48);
  const warmLight = color(0xffdc93);
  const moonlight = color(0xffebbe);

  function atChapter(index) {
    return themes[((index % themes.length) + themes.length) % themes.length];
  }

  function current(distance) {
    const chapter = distance / chapterLength;
    const index = Math.floor(chapter + 0.5);
    const time = chapter - index;
    const here = atChapter(index);
    const other = atChapter(index + Math.sign(time));
    const progress = Math.max(0, Math.abs(time) - 0.22) / 0.28;
    const blend = progress * progress * (3 - 2 * progress) * 0.5;
    return {
      id: here.id,
      sky: here.sky.map((stop, stopIndex) => mix(stop, other.sky[stopIndex], blend)),
      fog: mix(here.fog, other.fog, blend),
      road: mix(here.road, other.road, blend),
      curb: mix(here.curb, other.curb, blend),
      terrain: mix(here.terrain, other.terrain, blend)
    };
  }

  window.createPelicanLandscape = ({ oval, box, tube, rock, shadow }) => {
    let journey = 0;
    let left = -13;
    let right = 7;
    let cameraYaw = 0;

    function visible(x, z, radius) {
      const screenX = x - z * Math.tan(cameraYaw);
      return screenX > left - radius && screenX < right + radius;
    }

    function contact(x, z, size, alpha = 0.22) {
      shadow([x, -0.062, z], [size, 1, size * 0.65], trackShadow, alpha);
    }

    function cloud(x, y, z, size, fill) {
      oval([x, y, z], [size * 0.77, size * 0.20, size * 0.40], fill);
      oval([x - size * 0.32, y + size * 0.14, z], [size * 0.32, size * 0.28, size * 0.28], fill);
      oval([x + size * 0.12, y + size * 0.22, z - size * 0.04], [size * 0.41, size * 0.30, size * 0.32], fill);
      oval([x + size * 0.53, y + size * 0.07, z], [size * 0.34, size * 0.20, size * 0.22], fill);
    }

    function tree(x, z, size, seed) {
      const y = size * 0.75;
      const sway = (random(seed) - 0.5) * size * 0.37;
      contact(x, z, size * 0.48);
      tube([x, -0.09, z], [x + sway, y + size * 0.18, z], size * 0.070, cedar);
      oval([x + sway, y, z], [size * 0.36, size * 0.44, size * 0.34], green);
      oval([x + sway - size * 0.24, y + size * 0.09, z + size * 0.04],
        [size * 0.27, size * 0.36, size * 0.29], sage, [0, 0, 0.16]);
      oval([x + sway + size * 0.15, y + size * 0.28, z - size * 0.06],
        [size * 0.29, size * 0.36, size * 0.26], mutedGreen);
    }

    function lamp(x, z, size) {
      const y = 1.38 * size;
      tube([x, -0.09, z], [x, y, z], 0.025 * size, dustyBlue);
      tube([x, y, z], [x + 0.14 * size, y + 0.15 * size, z], 0.023 * size, dustyBlue);
      tube([x + 0.14 * size, y + 0.15 * size, z], [x + 0.34 * size, y + 0.15 * size, z],
        0.024 * size, dustyBlue);
      oval([x + 0.34 * size, y + 0.125 * size, z], [0.12 * size, 0.055 * size, 0.086 * size], dustyBlue);
      oval([x + 0.34 * size, y + 0.095 * size, z], [0.090 * size, 0.031 * size, 0.065 * size], warmLight);
      box([x, 0.01, z], [0.087 * size, 0.073 * size, 0.084 * size], almond);
    }

    function building(x, z, width, height, depth, fill, trim, seed) {
      box([x, height / 2 - 0.07, z], [width / 2, height / 2, depth / 2], fill);
      box([x, height - 0.08, z], [width * 0.53, 0.073, depth * 0.55], trim);
      box([x - width * 0.18, height + 0.04, z - depth * 0.11], [width * 0.26, 0.17, depth * 0.31], fill);
      const facade = z + depth / 2;
      box([x, 0.1, facade + 0.01], [width * 0.50, 0.118, 0.10], trim);
      const columns = width > 1.3 ? 3 : 2;
      const rows = Math.min(4, Math.floor(height / 0.56));
      const columnWidth = width / (columns + 0.85);
      for (let column = 0; column < columns; column++) {
        const windowX = x + (column - (columns - 1) / 2) * columnWidth;
        for (let row = 0; row < rows; row++) {
          const windowY = 0.57 + row * 0.49;
          const lit = random(seed + column * 13.3 + row * 7.1) > 0.60;
          box([windowX, windowY, facade + 0.016], [columnWidth * 0.25, 0.153, 0.030], lit ? warmLight : blueGlass);
          box([windowX, windowY - 0.144, facade + 0.046], [columnWidth * 0.31, 0.029, 0.042], trim);
        }
      }
    }

    function city(x, seed) {
      const z = -4.90;
      if (visible(x, z, 7)) {
        building(x - 2.52, z - 0.22, 1.65, 2.23, 0.88, dustyBlue, lightGlass, seed + 1);
        building(x - 0.56, z - 0.38, 1.91, 1.90, 0.91, almond, ivory, seed + 2);
        building(x + 1.34, z - 0.65, 1.59, 2.73, 0.99, sage, lightGlass, seed + 3);
        building(x + 2.78, z - 0.17, 1.21, 2.14, 0.8, apricot, almond, seed + 4);
      }
      if (visible(x, -10, 7)) {
        for (let block = 0; block < 6; block++) {
          const height = 1.16 + random(seed * 17 + block + 11) * 1.20;
          box([x - 3.12 + block * 1.23, height / 2 - 0.12, -8.5 - random(block + seed) * 1.75],
            [0.55, height / 2, 0.68], dustyBlue);
        }
      }
      if (visible(x, -2.9, 5)) {
        tree(x - 1.98, -3.76, 0.95, seed);
        tree(x + 1.15, -3.31, 1.05, seed + 4);
        lamp(x + 2.25, -2.37, 0.89);
        const benchX = x - 0.30;
        box([benchX, 0.25, -2.94], [0.39, 0.052, 0.16], cedar);
        box([benchX, 0.39, -3.07], [0.39, 0.072, 0.044], apricot);
        box([benchX - 0.23, 0.08, -2.94], [0.054, 0.163, 0.134], dustyBlue);
        box([benchX + 0.23, 0.08, -2.94], [0.054, 0.163, 0.134], dustyBlue);
      }
      if (visible(x, -13, 5)) cloud(x - 1.1, 4.3, -7.5, 1.14, ivory);
    }

    function palm(x, z, size, lean) {
      contact(x, z, size * 0.59);
      const leanX = x + lean * size * 0.39;
      const top = size * 2.35;
      const trunk = [
        [x, -0.065, z],
        [x + lean * size * 0.04, size * 0.88, z],
        [x + lean * size * 0.17, size * 1.68, z - 0.06],
        [leanX, top, z - 0.12]
      ];
      for (let index = 1; index < trunk.length; index++) {
        const radius = size * (0.09 - index * 0.01);
        tube(trunk[index - 1], trunk[index], radius, bark);
        oval(trunk[index - 1], [radius, radius, radius], bark);
      }
      const frond = color(0x73aa91);
      for (let branch = 0; branch < 6; branch++) {
        const angle = branch * Math.PI / 3 + lean * 0.1;
        const radial = 0.37 + random(branch + 0.9) * 0.28;
        const leafX = leanX + Math.cos(angle) * size * radial;
        const leafZ = z - 0.12 + Math.sin(angle) * size * radial;
        oval([leafX, top - size * 0.09, leafZ],
          [size * 0.58, size * 0.10, size * 0.164], branch % 2 ? green : frond,
          [0, -angle, -0.23]);
      }
      oval([leanX, top + size * 0.05, z - 0.10], [size * 0.20, size * 0.12, size * 0.17], sage);
      oval([leanX + size * 0.11, top - size * 0.10, z + 0.01], [0.10, 0.10, 0.078], bark);
    }

    function umbrella(x, z, size) {
      const top = size * 1.18;
      contact(x, z, size * 0.48, 0.14);
      tube([x, -0.08, z], [x + size * 0.15, top, z - 0.067], 0.028 * size, ivory);
      const center = x + size * 0.15;
      oval([center, top - size * 0.024, z - 0.067], [size * 0.58, size * 0.16, size * 0.54], apricot,
        [-0.08, 0, -0.11]);
      for (let index = 0; index < 5; index++) {
        const angle = Math.PI * 2 * index / 5;
        oval([center + Math.cos(angle) * size * 0.32, top + size * (0.073 - Math.cos(angle) * 0.034),
          z - 0.067 + Math.sin(angle) * size * 0.29], [size * 0.22, 0.034 * size, size * 0.075], ivory,
        [0, -angle, -0.18]);
      }
    }

    function beach(x, seed, distance) {
      if (visible(x, -6, 6)) {
        box([x, -0.08, -11.55], [chapterWidth * 0.54, 0.13, 6.7], color(0x78bcb7));
        const tide = (1 + Math.sin(distance * 1.7 + seed)) * 0.19;
        for (let row = 0; row < 3; row++) {
          const fill = row === 0 ? color(0xc9e3cb) : color(0xb4ded3);
          for (let foam = 0; foam < 3; foam++) {
            oval([x - 2.43 + foam * 2.28 + row * 0.29, 0.046 + tide * 0.10, -4.99 - row * 1.52 + tide],
              [0.82, 0.036, 0.099], fill, [0, -0.073, 0]);
          }
        }
      }
      if (visible(x, -3.8, 6)) {
        palm(x - 1.84, -3.45, 0.96, 1);
        palm(x + 1.91, -4.70, 1.12, -1);
        umbrella(x + 0.43, -4.40, 0.90);
        oval([x + 2.75, -0.068, -2.61], [0.70, 0.12, 0.46], color(0xeac895));
        rock([x - 0.83, 0.004, -2.28], [0.14, 0.092, 0.11], almond, [0.18, 0.4, 0.04]);
      }
      if (visible(x, -13, 5)) cloud(x - 1.2, 4.5, -13.8, 1.35, ivory);
    }

    function cactus(x, z, size) {
      const cactusColor = color(0x749482);
      const xNear = x - size * 0.24;
      const xFar = x + size * 0.27;
      contact(x, z, size * 0.30);
      oval([x, size * 0.55, z], [size * 0.097, size * 0.65, size * 0.109], cactusColor);
      tube([x, size * 0.55, z], [xNear, size * 0.68, z], size * 0.065, dustyBlue);
      oval([xNear, size * 0.78, z], [size * 0.072, size * 0.22, size * 0.076], cactusColor);
      tube([x, size * 0.37, z], [xFar, size * 0.48, z + 0.013], size * 0.065, cactusColor);
      oval([xFar, size * 0.60, z + 0.013], [size * 0.069, size * 0.23, size * 0.079], cactusColor);
    }

    function desert(x, seed) {
      const copper = color(0xc37d6a);
      const peach = color(0xdd9c83);
      const sandstone = color(0xe3aa8a);
      if (visible(x, -8.8, 7)) {
        rock([x - 1.48, 0.72, -8.78], [2.14, 2.00, 1.70], darkRed, [0.035, 0.52, 0.07]);
        rock([x - 0.83, 0.89, -7.96], [1.73, 1.80, 1.45], copper, [0.18, -0.40, 0.02]);
        rock([x + 2.24, 0.62, -8.53], [2.03, 1.53, 1.41], peach, [-0.08, 0.25, 0.11]);
        rock([x + 0.42, 0.56, -7.87], [1.29, 1.33, 1.26], sandstone, [0.01, -0.24, -0.13]);
      }
      if (visible(x, -3.0, 5)) {
        oval([x - 1.26, -0.20, -4.66], [1.85, 0.51, 1.66], sandstone);
        oval([x + 1.66, -0.32, -4.18], [1.75, 0.51, 1.48], peach);
        cactus(x - 2.23, -2.43, 0.98);
        cactus(x + 1.62, -3.04, 0.73);
        for (let count = 0; count < 4; count++) {
          const stoneX = x - 2.62 + count * 1.77;
          const size = 0.045 + random(seed * 9 + count) * 0.20;
          rock([stoneX, 0.003, -2.08 - random(count + seed)], [size * 1.55, size, size], copper,
            [0.24, count * 1.17, 0]);
        }
      }
    }

    function pine(x, z, size, withSnow) {
      const trunk = withSnow ? color(0x827568) : color(0x5d5c78);
      const lower = withSnow ? dustyBlue : color(0x4f5e80);
      const upper = withSnow ? color(0x8eaeb6) : color(0x606e93);
      contact(x, z, size * 0.48, 0.19);
      tube([x, -0.09, z], [x, size * 0.51, z], size * 0.054, trunk);
      for (let tier = 0; tier < 3; tier++) {
        const y = size * (0.46 + tier * 0.30);
        const spread = size * (0.42 - tier * 0.09);
        oval([x, y, z], [spread, size * 0.43, spread * 0.79], tier % 2 ? lower : upper);
        if (withSnow) {
          oval([x, y + size * 0.14, z + spread * 0.08],
            [spread * 0.86, size * 0.29, spread * 0.71], snowWhite, [0, 0, tier % 2 ? 0.15 : -0.13]);
        }
      }
    }

    function night(x, seed, distance) {
      if (visible(x, -10.8, 7)) {
        rock([x - 2.14, 0.26, -7.26], [2.13, 1.21, 1.42], color(0x5e6a93), [0.1, 0.4, 0.14]);
        rock([x + 1.19, 0.24, -8.2], [2.48, 1.15, 1.68], color(0x717ba5), [0.1, 0.6, -0.11]);
        oval([x + 0.24, -0.04, -6.83], [2.72, 0.88, 1.75], color(0x687093));
      }
      if (visible(x, -4, 5)) {
        pine(x - 2.65, -4.40, 0.95, false);
        pine(x - 1.85, -4.36, 0.75, false);
        pine(x + 2.14, -3.6, 0.85, false);
        for (let bulb = 0; bulb < 4; bulb++) {
          const shimmer = 0.012 * Math.sin(distance * 4 + bulb);
          const sparkleX = x - 1.18 + bulb * 0.69;
          oval([sparkleX, 0.46 + random(seed + bulb) * 0.62, -3.4 - bulb * 0.24],
            [0.034 + shimmer, 0.036 + shimmer, 0.028 + shimmer], warmLight);
        }
      }
      if (visible(x, -13.5, 8)) {
        oval([x + 1.04, 2.97, -6.1], [0.48, 0.48, 0.44], moonlight);
        oval([x + 0.93, 3.11, -5.68], [0.115, 0.083, 0.029], color(0xf0d6a5), [0.05, -0.17, -0.22]);
        oval([x + 1.18, 2.86, -5.69], [0.15, 0.12, 0.027], color(0xf1dcae), [0.23, 0.29, 0.29]);
        for (let point = 0; point < 14; point++) {
          const node = seed * 19 + point;
          const level = 1.80 + random(node + 11) * 1.93;
          const starX = x - 3.12 + point * 0.46;
          const z = -5.70 - random(node + 12) * 1.3;
          const hue = point % 3 ? ivory : moonlight;
          const size = 0.020 + random(node + 17) * 0.023;
          oval([starX, level, z], [size, size, size], hue);
          if (point % 4 === 0) {
            oval([starX, level, z], [size * 0.49, size * 2.25, size * 0.62], hue);
            oval([starX, level, z], [size * 1.85, size * 0.43, size * 0.62], hue);
          }
        }
      }
    }

    function mountain(x, z, width, height, rotation) {
      const base = color(0x8eaabc);
      rock([x, 0.38, z], [width, height, width * 0.90], base, rotation);
      rock([x + width * 0.025, 0.44 + height * 0.57, z + 0.035],
        [width * 0.58, height * 0.46, width * 0.59], snowWhite, rotation);
    }

    function snow(x, seed, distance) {
      if (visible(x, -10.2, 7)) {
        mountain(x - 1.58, -9.7, 1.95, 2.33, [0.12, 0.25, 0.08]);
        mountain(x + 1.77, -9.3, 1.70, 1.95, [0.04, -0.15, 0.06]);
        oval([x - 1.06, -0.29, -5.26], [2.42, 0.78, 1.87], snowWhite);
        oval([x + 1.68, -0.24, -5.38], [2.20, 0.67, 1.77], color(0xcbdde2));
      }
      if (visible(x, -3.1, 5)) {
        pine(x - 2.22, -3.12, 0.93, true);
        pine(x + 0.72, -4.41, 1.29, true);
        pine(x + 1.83, -3.29, 0.81, true);
        oval([x - 0.70, -0.033, -2.00], [0.55, 0.14, 0.37], snowWhite);
      }
      if (visible(x, -5, 6)) {
        for (let flake = 0; flake < 15; flake++) {
          const index = seed * 45 + flake;
          const height = 4.82 - (4 + distance * (0.17 + random(index) * 0.18) + random(index + 8) * 4.8) % 4.8;
          const flakeX = x - 3.2 + random(index + 4) * 6.5 + Math.sin(distance + index) * 0.16;
          const size = 0.013 + random(index + 21) * 0.018;
          oval([flakeX, height, -2.2 - random(index + 15) * 6.6], [size, size, size], snowWhite);
        }
      }
    }

    const drawChapter = { city, beach, desert, night, snow };

    function render({ distance, width, yaw, mobile }) {
      journey = distance * travelSpeed;
      cameraYaw = yaw;
      left = mobile ? -width * 0.63 : -width * 0.82;
      right = mobile ? width * 0.70 : width * 0.47;
      const here = current(distance);
      const curbDepth = 0.105;
      box([0, -0.235, -3.7], [width * 1.6 + 12, 0.16, 14.52], here.terrain);
      box([0, -0.055, 0], [width * 1.7 + 13, 0.055, roadHalfWidth], here.road);
      box([0, -0.006, roadside - curbDepth], [width * 1.7 + 13, 0.047, curbDepth], here.curb);
      box([0, -0.051, roadHalfWidth + curbDepth], [width * 1.7 + 13, 0.029, curbDepth], here.curb);

      const first = Math.floor((journey + left - 4) / 0.72);
      const last = Math.ceil((journey + right + 4) / 0.72);
      for (let mark = first; mark <= last; mark++) {
        const x = mark * 0.72 - journey;
        box([x, 0.003, 0.81], [0.15, 0.004, 0.014], ivory);
        if (mark % 2 === 0) {
          box([x, 0.002, -1.32], [0.017, 0.004, 0.044], here.curb);
        }
      }

      // author:AI_orion Landscape boundaries travel in world space while the sky and path blend across each boundary.
      const nearChapter = Math.floor((journey + left - 8) / chapterWidth);
      const farChapter = Math.ceil((journey + right + 6) / chapterWidth);
      for (let chapter = nearChapter; chapter <= farChapter; chapter++) {
        const x = chapter * chapterWidth - journey;
        const landscape = atChapter(chapter);
        drawChapter[landscape.id](x, (chapter + 1) * 17, distance);
      }
    }

    return { current, render, travelSpeed };
  };
})();
