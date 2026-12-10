import { useEffect, useRef } from "react";

const vertex = "attribute vec2 corner; void main() { gl_Position = vec4(corner, 0.0, 1.0); }";

// Two copies of one glass flower behind a fluted pane: the page looks for look-alikes.
const fragment = `
precision highp float;
uniform vec2 size;
uniform float time;

float relief(vec2 p, float turn) {
  float angle = atan(p.y, p.x) + turn;
  float away = length(p);
  float petals = cos(6.0 * angle);
  float inside = clamp((0.39 + 0.055 * petals - away) / 0.26, 0.0, 1.0);
  return sqrt(inside * (2.0 - inside)) * (1.0 + 0.13 * petals * smoothstep(0.02, 0.28, away)) - 0.20 * smoothstep(0.17, 0.0, away);
}

vec4 glass(vec2 p, float turn, float shift) {
  float d = 0.004;
  float h = relief(p, turn);
  vec2 slope = vec2(relief(p + vec2(d, 0.0), turn) - relief(p - vec2(d, 0.0), turn),
                    relief(p + vec2(0.0, d), turn) - relief(p - vec2(0.0, d), turn)) / (2.0 * d);
  vec3 normal = normalize(vec3(-slope * 0.26, 1.0));
  float rim = 1.0 - normal.z;
  float phase = rim * 0.95 + normal.x * 0.30 - normal.y * 0.24 + h * 0.22 + shift + time * 0.03;
  vec3 film = vec3(0.815, 0.775, 0.95) + vec3(0.115, 0.115, 0.05) * cos(6.2831 * (phase * vec3(1.0, 1.1, 1.25) + vec3(0.08, 0.36, 0.60)));
  film = mix(film, vec3(0.40, 0.31, 0.74), smoothstep(0.30, 0.95, rim) * 0.66);
  film += pow(max(dot(normal, normalize(vec3(-0.5, 0.7, 0.8))), 0.0), 26.0) * 0.42;
  return vec4(film, smoothstep(0.02, 0.16, h));
}

void main() {
  vec2 p = (gl_FragCoord.xy - 0.5 * size) / size.y;
  float width = 0.066;
  float part = fract(p.x / width) - 0.5;
  float fluted = smoothstep(-0.30, 0.42, p.x);
  vec2 q = vec2((floor(p.x / width) + 0.5 + part * mix(1.0, 3.4, fluted)) * width, p.y);
  float turn = time * 0.10;
  vec4 copy = glass((q - vec2(0.32, 0.0)) * 1.06, turn + 0.25, 0.42);
  vec4 first = glass((q - vec2(-0.16, 0.0)) * 1.06, turn, 0.0);
  copy.a *= 0.62;
  vec3 color = first.rgb * first.a + copy.rgb * copy.a * (1.0 - first.a);
  float alpha = first.a + copy.a * (1.0 - first.a);
  color *= 1.0 - fluted * 0.16 * abs(part);
  gl_FragColor = vec4(color, alpha);
}`;

function link(gl: WebGLRenderingContext): WebGLProgram | null {
  const result = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]] as const) {
    const shader = gl.createShader(type);
    if (!shader) return null;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(result, shader);
  }
  gl.linkProgram(result);
  return gl.getProgramParameter(result, gl.LINK_STATUS) ? result : null;
}

/** Decoration. Without WebGL nothing is drawn; with reduced motion it stands still. */
export function GlassShape() {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const element = canvas.current;
    const gl = element?.getContext("webgl", { alpha: true, premultipliedAlpha: true, antialias: false });
    const program = gl && link(gl);
    if (!element || !gl || !program) return;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const corner = gl.getAttribLocation(program, "corner");
    gl.enableVertexAttribArray(corner);
    gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
    const size = gl.getUniformLocation(program, "size");
    const time = gl.getUniformLocation(program, "time");
    const draw = (seconds: number) => {
      const scale = Math.min(devicePixelRatio, 1.5);
      const width = Math.round(element.clientWidth * scale), height = Math.round(element.clientHeight * scale);
      if (!width || !height) return;
      if (element.width !== width || element.height !== height) Object.assign(element, { width, height });
      gl.viewport(0, 0, width, height);
      gl.uniform2f(size, width, height);
      gl.uniform1f(time, seconds);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    let frame = 0, shown = 0, visible = true;
    const loop = (now: number) => {
      frame = requestAnimationFrame(loop);
      if (!visible || now - shown < 33) return;
      shown = now;
      draw(now / 1000);
    };
    const inView = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; });
    const resized = new ResizeObserver(() => draw(shown / 1000));
    inView.observe(element);
    resized.observe(element);
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) frame = requestAnimationFrame(loop);
    return () => {
      cancelAnimationFrame(frame);
      inView.disconnect();
      resized.disconnect();
    };
  }, []);
  return <canvas ref={canvas} className="glass-shape" aria-hidden="true" />;
}
