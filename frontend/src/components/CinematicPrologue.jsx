import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import gsap from 'gsap'
import { ArrowUpRight } from 'lucide-react'
import DataRain from './DataRain.jsx'
import LycorisSpecimen from './LycorisSpecimen.jsx'
import './cinematic-prologue.css'

export default function CinematicPrologue({ open, onFinish }) {
  const overlayRef = useRef(null)
  const skipRef = useRef(null)
  const timelineRef = useRef(null)
  const sceneProgressRef = useRef(0)
  const [reducedMotion, setReducedMotion] = useState(() =>
    window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false,
  )

  useEffect(() => {
    const media = window.matchMedia?.('(prefers-reduced-motion: reduce)')
    if (!media) return undefined
    const update = () => setReducedMotion(media.matches)
    media.addEventListener?.('change', update)
    return () => media.removeEventListener?.('change', update)
  }, [])

  useEffect(() => {
    if (!open || !overlayRef.current) return undefined
    const overlay = overlayRef.current
    skipRef.current?.focus({ preventScroll: true })
    const previousOverflow = document.documentElement.style.overflow
    document.documentElement.style.overflow = 'hidden'
    const driver = { progress: 0 }
    const syncScene = () => { sceneProgressRef.current = driver.progress }
    const timeline = gsap.timeline({ onComplete: onFinish })
    timelineRef.current = timeline

    if (reducedMotion) {
      driver.progress = 0.42
      syncScene()
      gsap.set('.prologue-light', { autoAlpha: 0.68, scale: 1 })
      gsap.set('.prologue-kanji', { autoAlpha: 0.13, y: 0 })
      gsap.set('.prologue-flower, .prologue-phase-artifact', { autoAlpha: 1, y: 0, scale: 1 })
      timeline.to({}, { duration: 0.9 })
        .to(overlay, { autoAlpha: 0, duration: 0.28, ease: 'none' })
    } else {
      timeline
        .fromTo('.prologue-light', { autoAlpha: 0, scale: 0.72 }, { autoAlpha: 0.82, scale: 1, duration: 2.2, ease: 'power2.out' }, 0)
        .fromTo('.prologue-kanji', { autoAlpha: 0, y: 22 }, { autoAlpha: 0.12, y: 0, duration: 2.3, stagger: 0.18, ease: 'power2.out' }, 0.35)
        .fromTo('.prologue-awakening', { autoAlpha: 0, y: 14, filter: 'blur(8px)' }, { autoAlpha: 1, y: 0, filter: 'blur(0px)', duration: 1.1, ease: 'power2.out' }, 0.85)
        .to(driver, { progress: 0.12, duration: 2.4, ease: 'none', onUpdate: syncScene }, 0)
        .fromTo('.prologue-flower', { autoAlpha: 0, scale: 1.035 }, { autoAlpha: 1, scale: 1, duration: 1.3, ease: 'power2.out' }, 2.15)
        .fromTo('.prologue-phase-artifact', { autoAlpha: 0, y: 18, filter: 'blur(7px)' }, { autoAlpha: 1, y: 0, filter: 'blur(0px)', duration: 0.85, ease: 'power3.out' }, 2.45)
        .to(driver, { progress: 0.56, duration: 3.55, ease: 'none', onUpdate: syncScene }, 2.1)
        .to('.prologue-phase-artifact', { autoAlpha: 0, y: -12, duration: 0.45, ease: 'power2.in' }, 6.25)
        .to(driver, { progress: 1, duration: 2.9, ease: 'none', onUpdate: syncScene }, 6.05)
        .to(overlay, { autoAlpha: 0, duration: 1.05, ease: 'power2.inOut' }, 10.05)
    }

    return () => {
      timeline.kill()
      document.documentElement.style.overflow = previousOverflow
      if (timelineRef.current === timeline) timelineRef.current = null
    }
  }, [onFinish, open, reducedMotion])

  const skip = () => {
    timelineRef.current?.kill()
    if (!overlayRef.current || reducedMotion) {
      onFinish()
      return
    }
    gsap.to(overlayRef.current, { autoAlpha: 0, duration: 0.42, ease: 'power2.inOut', onComplete: onFinish })
  }

  if (!open) return null

  return createPortal(
    <div ref={overlayRef} className="cinematic-prologue" role="dialog" aria-modal="true" aria-label="Project Studio cinematic introduction">
      <DataRain className="prologue-rain" count={260} flowSpeed={0.34} autopilot={false} />
      <div className="prologue-veil" aria-hidden="true" />
      <div className="prologue-light" aria-hidden="true" />
      <div className="prologue-kanji prologue-kanji--one" aria-hidden="true" lang="ja">学</div>
      <div className="prologue-kanji prologue-kanji--two" aria-hidden="true" lang="ja">創</div>
      <div className="prologue-kanji prologue-kanji--three" aria-hidden="true" lang="ja">評</div>

      <div className="prologue-flower">
        <LycorisSpecimen
          id="prologue-specimen"
          className="prologue-specimen"
          name="02"
          studio="PROJECT STUDIO"
          year="MISSION 02"
          description="An idea takes shape as a student project, supported by evidence and continuous feedback."
          specs={['STUDENT PROJECTS', 'CLEAR ASSESSMENT', 'USEFUL FEEDBACK']}
          tagline={[{ text: 'Ideas' }, { text: 'become', small: true }, { text: 'projects' }]}
          multilingual="秘·伝·書"
          ligatureWord="PROJECT"
          links={[
            { label: 'PROJECT STUDIO', href: '#mission' },
            { label: 'ASSESSMENT', href: '#details' },
          ]}
          fontFamily={'"Cormorant Garamond", "Noto Serif JP", Georgia, serif'}
          fontHref={null}
          ink="#10080C"
          bone="#F1E8D5"
          crimson="#B51226"
          height="100svh"
          alive
          sceneProgressRef={sceneProgressRef}
          workflowPanels
        />
      </div>

      <div className="prologue-awakening">
        <span className="prologue-overline">PROJECT STUDIO / MISSION 02</span>
        <span className="prologue-awakening-title">An idea begins to take shape</span>
        <span className="prologue-awakening-jp" lang="ja">目覚め</span>
      </div>

      <div className="prologue-phase-artifact">
        <span className="prologue-phase-rule" />
        <span>PROJECT 02</span>
        <small>CREATE / ASSESS / IMPROVE</small>
      </div>

      <div className="prologue-corner prologue-corner--left">MISSION 02 <i>—</i> PROJECT MENTORSHIP</div>
      <div className="prologue-corner prologue-corner--right">LEARNING PROJECT / 001</div>
      <button ref={skipRef} className="prologue-skip" type="button" onClick={skip}>
        Skip intro <ArrowUpRight size={14} />
      </button>
    </div>,
    document.body,
  )
}
