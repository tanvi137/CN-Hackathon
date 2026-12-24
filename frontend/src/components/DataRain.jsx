import { useEffect, useRef } from 'react'
import './data-rain.css'

const STEP = 1 / 60
const TRAIL = 14
const MAX_PARTICLES = 1800
const TAU = Math.PI * 2
const PALETTE = ['#F1E8D5', '#D6A84B', '#B51226']
const clamp = (value, min, max) => Math.max(min, Math.min(max, value))
const random = (min, max) => min + Math.random() * (max - min)

/** Lightweight canvas data field with cursor wake and vortex trails. */
export default function DataRain({ className = '', count, flowSpeed = 1, autopilot = true, enabled = true, subtle = false }) {
  const rootRef = useRef(null)
  const canvasRef = useRef(null)

  useEffect(() => {
    const root = rootRef.current
    const canvas = canvasRef.current
    const ctx = canvas?.getContext('2d', { alpha: true })
    if (!root || !canvas || !ctx) return undefined

    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
    const particles = []
    const vortices = []
    const pointer = { x: 0, y: 0, tx: 0, ty: 0, vx: 0, vy: 0, active: false, influence: 0 }
    let width = 1
    let height = 1
    let dpr = 1
    let raf = 0
    let last = 0
    let accumulator = 0
    let elapsed = 0
    let quality = 1
    let slowFrames = 0
    let fastFrames = 0
    let frameAverage = 16.7
    let workAverage = 4

    const particleLimit = () => {
      const requested = count ?? (width * height) / 420
      const responsiveCount = width < 680 ? Math.min(requested, 620) : requested
      return clamp(Math.round(responsiveCount), 300, MAX_PARTICLES)
    }
    const spawn = (p, anywhere = false) => {
      p.x = anywhere ? Math.random() * width : random(-30, width + 30)
      p.y = anywhere ? Math.random() * height : random(-100, -20)
      p.z = random(0.4, 1)
      p.speed = random(58, 120) * flowSpeed
      p.vx = 0
      p.vy = p.speed
      p.hue = 0
      p.trail = Array.from({ length: TRAIL }, () => [p.x, p.y])
    }
    const resize = () => {
      const rect = root.getBoundingClientRect()
      width = Math.max(1, rect.width)
      height = Math.max(1, rect.height)
      dpr = Math.min(window.devicePixelRatio || 1, 1.5, Math.sqrt(3_000_000 / (width * height)))
      canvas.width = Math.round(width * dpr)
      canvas.height = Math.round(height * dpr)
      canvas.style.width = `${width}px`
      canvas.style.height = `${height}px`
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      const target = reduced ? Math.min(600, particleLimit()) : Math.round(particleLimit() * quality)
      while (particles.length < target) {
        const p = {}
        spawn(p, true)
        particles.push(p)
      }
      particles.length = target
      draw()
    }
    const onPointerMove = (event) => {
      const rect = root.getBoundingClientRect()
      pointer.tx = event.clientX - rect.left
      pointer.ty = event.clientY - rect.top
      pointer.active = true
    }
    const onPointerLeave = () => { pointer.active = false }

    const simulate = () => {
      elapsed += STEP
      if (!pointer.active && autopilot && !reduced) {
        pointer.tx = width * (0.5 + 0.3 * Math.sin(elapsed * 0.37))
        pointer.ty = height * (0.5 + 0.27 * Math.sin(elapsed * 0.51 + 1.2))
      }
      pointer.influence += ((pointer.active || (autopilot && !reduced) ? 1 : 0) - pointer.influence) * 0.08
      const oldX = pointer.x
      const oldY = pointer.y
      pointer.x += (pointer.tx - pointer.x) * 0.22
      pointer.y += (pointer.ty - pointer.y) * 0.22
      pointer.vx += ((pointer.x - oldX) / STEP - pointer.vx) * 0.16
      pointer.vy += ((pointer.y - oldY) / STEP - pointer.vy) * 0.16

      const cursorSpeed = Math.hypot(pointer.vx, pointer.vy)
      const radius = 48 + Math.min(cursorSpeed * 0.02, 28)
      if (pointer.influence > 0.3 && cursorSpeed > 50 && Math.random() < 0.45) {
        const sign = Math.random() > 0.5 ? 1 : -1
        vortices.push({ x: pointer.x - pointer.vx / Math.max(cursorSpeed, 1) * 30, y: pointer.y - pointer.vy / Math.max(cursorSpeed, 1) * 30, spin: sign * cursorSpeed * 0.55, age: 0 })
        if (vortices.length > 18) vortices.shift()
      }
      for (let i = vortices.length - 1; i >= 0; i--) {
        vortices[i].age += STEP
        vortices[i].spin *= 0.985
        if (vortices[i].age > 1.7) vortices.splice(i, 1)
      }

      for (const p of particles) {
        const x = p.x
        const y = p.y
        const phase = elapsed * 0.25 + x * 0.006 + y * 0.004
        let tx = Math.sin(phase) * 12 * p.z
        let ty = p.speed + Math.cos(phase * 0.8) * 8 * p.z
        if (pointer.influence > 0.01) {
          const dx = x - pointer.x
          const dy = y - pointer.y
          const distance = Math.max(1, Math.hypot(dx, dy))
          const nx = dx / distance
          const ny = dy / distance
          const flowX = -pointer.vx
          const flowY = p.speed - pointer.vy
          const along = dx * flowX + dy * flowY
          const cross = dx * flowY - dy * flowX
          const wake = along > 0 ? Math.exp(-along / (radius * 5)) * Math.exp(-Math.pow(cross / (radius * 1.5), 2)) : 0
          const repel = distance < radius * 3 ? (1 - distance / (radius * 3)) * 95 : 0
          tx += (nx * repel - (flowX / 500) * wake * 90) * pointer.influence
          ty += (ny * repel - (flowY / 500) * wake * 90) * pointer.influence
        }
        for (const vortex of vortices) {
          const dx = x - vortex.x
          const dy = y - vortex.y
          const d2 = dx * dx + dy * dy + 120
          if (d2 < 30000) {
            const force = (vortex.spin / d2) * (1 - d2 / 30000) * p.z
            tx += -dy * force * 0.12
            ty += dx * force * 0.12
          }
        }
        p.vx += (tx - p.vx) * 0.12
        p.vy += (ty - p.vy) * 0.12
        const speed = Math.hypot(p.vx, p.vy)
        if (speed > 420) { p.vx *= 420 / speed; p.vy *= 420 / speed }
        p.x += p.vx * STEP
        p.y += p.vy * STEP
        p.hue = clamp(speed / Math.max(p.speed, 1), 0, 2)
        p.trail.unshift([p.x, p.y])
        p.trail.length = TRAIL
        if (p.y > height + 30 || p.x < -80 || p.x > width + 80) spawn(p)
      }
    }

    function draw() {
      ctx.clearRect(0, 0, width, height)
      ctx.save()
      ctx.globalCompositeOperation = 'lighter'
      for (let bucket = 0; bucket < 3; bucket++) {
        const lineScale = subtle ? 0.75 : 1
        const dotScale = subtle ? 0.65 : 1
        const alphaScale = subtle ? 0.82 : 1
        ctx.strokeStyle = PALETTE[bucket]
        ctx.globalAlpha = [0.4, 0.58, 0.78][bucket] * alphaScale
        ctx.lineWidth = [0.8, 1, 1.2][bucket] * lineScale
        ctx.beginPath()
        for (const p of particles) {
          const pBucket = p.hue < 0.8 ? 0 : p.hue < 1.35 ? 1 : 2
          if (pBucket !== bucket || p.trail.length < 2) continue
          ctx.moveTo(p.trail[0][0], p.trail[0][1])
          for (let i = 1; i < p.trail.length; i++) ctx.lineTo(p.trail[i][0], p.trail[i][1])
        }
        ctx.stroke()
        ctx.fillStyle = PALETTE[bucket]
        ctx.globalAlpha = [0.23, 0.34, 0.48][bucket] * alphaScale
        ctx.beginPath()
        for (const p of particles) {
          const pBucket = p.hue < 0.8 ? 0 : p.hue < 1.35 ? 1 : 2
          if (pBucket === bucket) {
            const radius = 1.45 * dotScale
            ctx.moveTo(p.x + radius, p.y)
            ctx.arc(p.x, p.y, radius, 0, TAU)
          }
        }
        ctx.fill()
      }
      ctx.globalAlpha = 0.18
      for (const vortex of vortices) {
        const radius = 10 + vortex.age * 24
        ctx.strokeStyle = PALETTE[1]
        ctx.beginPath()
        ctx.arc(vortex.x, vortex.y, radius, vortex.age * (vortex.spin > 0 ? 3 : -3), vortex.age * (vortex.spin > 0 ? 3 : -3) + Math.PI * 1.4)
        ctx.stroke()
      }
      if (pointer.influence > 0.03) {
        const glow = ctx.createRadialGradient(pointer.x, pointer.y, 0, pointer.x, pointer.y, 90)
        glow.addColorStop(0, 'rgba(214,168,75,0.12)')
        glow.addColorStop(1, 'rgba(181,18,38,0)')
        ctx.globalAlpha = pointer.influence
        ctx.fillStyle = glow
        ctx.beginPath()
        ctx.arc(pointer.x, pointer.y, 90, 0, TAU)
        ctx.fill()
      }
      ctx.restore()
    }

    const frame = (now) => {
      const dt = Math.min(0.05, Math.max(0, (now - last) / 1000))
      last = now
      accumulator += dt
      const start = performance.now()
      let steps = 0
      while (accumulator >= STEP && steps < 3) {
        simulate()
        accumulator -= STEP
        steps++
      }
      if (steps === 3) accumulator = 0
      if (steps) draw()
      const work = performance.now() - start
      if (dt > 0) {
        frameAverage += (dt * 1000 - frameAverage) * 0.05
        workAverage += (work - workAverage) * 0.05
        if (frameAverage > 21 || workAverage > 13) { slowFrames++; fastFrames = 0 }
        else if (frameAverage < 18 && workAverage < 9) { fastFrames++; slowFrames = 0 }
        else { slowFrames = 0; fastFrames = 0 }
        if (slowFrames > 45 && quality > 0.45) {
          quality = Math.max(0.45, quality - 0.12)
          slowFrames = 0
          resize()
        } else if (fastFrames > 150 && quality < 1) {
          quality = Math.min(1, quality + 0.06)
          fastFrames = 0
          resize()
        }
      }
      raf = requestAnimationFrame(frame)
    }

    resize()
    const observer = new ResizeObserver(resize)
    observer.observe(root)
    if (reduced || !enabled) {
      if (!reduced && !enabled) return () => observer.disconnect()
      for (let i = 0; i < 24; i++) simulate()
      draw()
    } else {
      window.addEventListener('pointermove', onPointerMove, { passive: true })
      window.addEventListener('pointerdown', onPointerMove, { passive: true })
      window.addEventListener('blur', onPointerLeave)
      root.addEventListener('pointerleave', onPointerLeave)
      let visibilityPaused = false
      const onVisibility = () => {
        if (document.hidden) { cancelAnimationFrame(raf); visibilityPaused = true }
        else if (visibilityPaused) { last = performance.now(); raf = requestAnimationFrame(frame); visibilityPaused = false }
      }
      document.addEventListener('visibilitychange', onVisibility)
      last = performance.now()
      raf = requestAnimationFrame(frame)
      return () => {
        cancelAnimationFrame(raf)
        observer.disconnect()
        window.removeEventListener('pointermove', onPointerMove)
        window.removeEventListener('pointerdown', onPointerMove)
        window.removeEventListener('blur', onPointerLeave)
        root.removeEventListener('pointerleave', onPointerLeave)
        document.removeEventListener('visibilitychange', onVisibility)
      }
    }
    return () => observer.disconnect()
  }, [autopilot, count, enabled, flowSpeed, subtle])

  return (
    <div ref={rootRef} className={`data-rain ${className}`} aria-hidden="true">
      <canvas ref={canvasRef} className="data-rain__canvas" />
      <div className="data-rain__vignette" />
      <div className="data-rain__grain" />
    </div>
  )
}
