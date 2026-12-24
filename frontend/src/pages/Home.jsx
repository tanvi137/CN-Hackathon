import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowDown, ArrowDownRight, ArrowUpRight, Menu, ScrollText, UserRound, X } from 'lucide-react'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import DataRain from '../components/DataRain.jsx'
import LycorisSpecimen from '../components/LycorisSpecimen.jsx'
import CinematicPrologue from '../components/CinematicPrologue.jsx'
import './home.css'

const navigation = [
  ['Overview', '#mission'],
  ['Project showcase', '#specimen'],
  ['How mentorship works', '#details'],
]

const rites = [
  {
    slug: 'assemble', number: 'IDEA', index: '01 / DEFINE', title: 'Frame a question',
    copy: 'Set a project goal, define the problem, and record the academic context that will shape useful feedback.',
    note: 'THE CONTEXT', tone: 'rite-card--paper',
  },
  {
    slug: 'imagine', number: 'BUILD', index: '02 / DEVELOP', title: 'Shape your project',
    copy: 'Explore a question, develop an idea, and explain how your project responds to the assignment.',
    note: 'THE PROJECT', tone: 'rite-card--ink',
  },
  {
    slug: 'create', number: 'GROW', index: '03 / IMPROVE', title: 'Learn from evidence',
    copy: 'Review advisory, evidence-linked assessment, choose a next step, and compare your work as it develops.',
    note: 'THE JOURNEY', tone: 'rite-card--red',
  },
]

export default function Home({ introVisible, onFinishIntro }) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [activeSection, setActiveSection] = useState('mission')
  const navigate = useNavigate()
  const pageRef = useRef(null)
  const artifactRef = useRef(null)
  const sunRef = useRef(null)
  const heroVisualRef = useRef(null)

  useEffect(() => {
    gsap.registerPlugin(ScrollTrigger)
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const ctx = gsap.context(() => {
      if (reduced) return
      const intro = gsap.timeline({ defaults: { ease: 'power3.out' } })
      intro.from('.hero-kicker, .hero-title-line, .hero-copy, .hero-actions, .hero-scroll', {
        y: 24, opacity: 0, duration: 0.8, stagger: 0.12, clearProps: 'all',
      }, 0.2)
      intro.from('.hero-artifact', { opacity: 0, scale: 0.84, rotate: -12, duration: 1.25 }, 0.42)
      intro.from('.hero-emblem', { scale: 0.4, opacity: 0, duration: 0.7, ease: 'back.out(2)' }, 0.9)

      const artifactStage = document.querySelector('#specimen .lys-stage')
      if (artifactStage) {
        gsap.fromTo(artifactStage, { autoAlpha: 0.82, scale: 0.985 }, {
          autoAlpha: 1, scale: 1, duration: 1.15, ease: 'power2.out',
          scrollTrigger: { trigger: '#specimen', start: 'top 88%', once: true },
        })
      }

      gsap.utils.toArray('[data-reveal]').forEach((element) => {
        gsap.fromTo(element, { y: 34, opacity: 0 }, {
          y: 0, opacity: 1, duration: 0.8, ease: 'power2.out',
          scrollTrigger: { trigger: element, start: 'top 86%', once: true },
        })
      })
      if (artifactRef.current && sunRef.current) {
        gsap.timeline({
          scrollTrigger: { trigger: '#mission-intro', start: 'top bottom', end: 'bottom top', scrub: 1.1 },
        })
          .to(artifactRef.current, { rotateY: 28, rotateX: -8, yPercent: -18, ease: 'none' }, 0)
          .to(sunRef.current, { yPercent: 22, scale: 0.82, opacity: 0.46, ease: 'none' }, 0)
      }
      gsap.utils.toArray('.brush-divider').forEach((element) => {
        gsap.fromTo(element, { scaleX: 0, transformOrigin: 'left center' }, {
          scaleX: 1, duration: 1.1, ease: 'power3.inOut',
          scrollTrigger: { trigger: element, start: 'top 90%', once: true },
        })
      })
    }, pageRef)
    return () => ctx.revert()
  }, [])

  useEffect(() => {
    const targets = navigation
      .map(([, href]) => document.querySelector(href))
      .filter(Boolean)
    const observer = new IntersectionObserver((entries) => {
      const visible = entries.filter((entry) => entry.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0]
      if (visible) setActiveSection(visible.target.id)
    }, { rootMargin: '-18% 0px -62% 0px', threshold: [0, 0.1, 0.25, 0.5] })
    targets.forEach((target) => observer.observe(target))
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const updateProgress = () => {
      const scrollable = document.documentElement.scrollHeight - window.innerHeight
      const progress = scrollable > 0 ? window.scrollY / scrollable : 0
      document.documentElement.style.setProperty('--scroll-progress', `${progress * 100}%`)
    }
    updateProgress()
    window.addEventListener('scroll', updateProgress, { passive: true })
    window.addEventListener('resize', updateProgress)
    return () => {
      window.removeEventListener('scroll', updateProgress)
      window.removeEventListener('resize', updateProgress)
      document.documentElement.style.removeProperty('--scroll-progress')
    }
  }, [])

  const closeMenu = () => setMenuOpen(false)
  const returnToHome = (event) => {
    event.preventDefault()
    closeMenu()
    navigate('/')
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        document.querySelector('#mission')?.scrollIntoView({
          behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
          block: 'start',
        })
      })
    })
  }
  const moveHero = (event) => {
    if (event.pointerType !== 'mouse' || !heroVisualRef.current) return
    const rect = event.currentTarget.getBoundingClientRect()
    const x = (event.clientX - rect.left) / rect.width - 0.5
    const y = (event.clientY - rect.top) / rect.height - 0.5
    heroVisualRef.current.style.setProperty('--parallax-x', `${x * 11}px`)
    heroVisualRef.current.style.setProperty('--parallax-y', `${y * 9}px`)
  }
  const resetHero = () => {
    if (!heroVisualRef.current) return
    heroVisualRef.current.style.setProperty('--parallax-x', '0px')
    heroVisualRef.current.style.setProperty('--parallax-y', '0px')
  }

  return (
    <>
    <main ref={pageRef} className="archive-page" id="top" inert={introVisible}>
      <div className="scroll-progress" aria-hidden="true" />
      <header className="archive-nav">
        <a className="brand-mark" href="#top" aria-label="Project Studio, return to top" onClick={closeMenu}>
          <span className="brand-seal"><ScrollText size={19} strokeWidth={1.7} /></span>
          <span className="brand-copy"><strong>PROJECT STUDIO</strong><small>AI PROJECT MENTORSHIP</small></span>
        </a>
        <nav className="desktop-nav" aria-label="Main navigation">
          {navigation.map(([label, href]) => href === '#mission'
            ? <Link to="/" onClick={returnToHome} key={href} className={activeSection === href.slice(1) ? 'is-active' : ''} aria-current={activeSection === href.slice(1) ? 'location' : undefined}>{label}</Link>
            : <a href={href} key={href} className={activeSection === href.slice(1) ? 'is-active' : ''} aria-current={activeSection === href.slice(1) ? 'location' : undefined}>{label}</a>)}
        </nav>
        <a className="nav-cta" href="#details" aria-label="Learn about contextual assessment">AI mentorship <ArrowUpRight size={15} /></a>
        <Link className="nav-cta nav-cta--admin" to="/admin/studio" aria-label="Open platform administration">Admin <ArrowUpRight size={15} /></Link>
        <Link className="participant-nav-link" to="/participant" aria-label="Open student portal"><UserRound size={15} /><span>Student portal</span></Link>
        <button className="menu-toggle" type="button" aria-label={menuOpen ? 'Close navigation menu' : 'Open navigation menu'} aria-expanded={menuOpen} aria-controls="mobile-navigation" onClick={() => setMenuOpen(!menuOpen)}>
          {menuOpen ? <X size={20} /> : <Menu size={20} />}
        </button>
        <nav id="mobile-navigation" className={`mobile-nav${menuOpen ? ' is-open' : ''}`} aria-label="Mobile navigation" aria-hidden={!menuOpen} inert={!menuOpen}>
          {navigation.map(([label, href], index) => href === '#mission'
            ? <Link to="/" onClick={returnToHome} key={href} aria-current={activeSection === href.slice(1) ? 'location' : undefined}><span>0{index + 1}</span>{label}<ArrowUpRight size={16} /></Link>
            : <a href={href} onClick={closeMenu} key={href} aria-current={activeSection === href.slice(1) ? 'location' : undefined}><span>0{index + 1}</span>{label}<ArrowUpRight size={16} /></a>)}
          <a className="mobile-nav-cta" href="#details" onClick={closeMenu}>AI mentorship <ArrowUpRight size={16} /></a>
          <Link className="mobile-nav-cta mobile-nav-admin" to="/admin/studio" onClick={closeMenu}>Admin <ArrowUpRight size={16} /></Link>
          <Link className="mobile-nav-portal" to="/participant" onClick={closeMenu}><UserRound size={16} /> Student portal <ArrowUpRight size={16} /></Link>
        </nav>
      </header>

      <section id="mission" className="hero-section" onPointerMove={moveHero} onPointerLeave={resetHero}>
        <DataRain className="hero-rain" count={750} flowSpeed={0.72} subtle enabled={!introVisible} />
        <div className="hero-sun" ref={sunRef} aria-hidden="true" />
        <div className="hero-fog hero-fog--one" aria-hidden="true" />
        <div className="hero-fog hero-fog--two" aria-hidden="true" />
        <div className="hero-grid" aria-hidden="true" />
        <div className="hero-inner">
          <div className="hero-copy-block">
            <p className="eyebrow hero-kicker"><span className="eyebrow-line" /> AI-powered continuous project mentorship <span className="eyebrow-code">[ MISSION 02 · PROJECT STUDIO ]</span></p>
            <h1 className="hero-title">
              <span className="hero-title-line">PROJECT</span>
              <span className="hero-title-line hero-title-last"><i>STUDIO</i></span>
            </h1>
            <p className="hero-copy">A workspace for students to shape academic projects, gather research evidence, receive contextual feedback, and improve their work across versions.</p>
            <div className="hero-actions">
              <a className="button button-primary" href="#rites"><span>Explore the workflow</span><ArrowUpRight size={17} /></a>
            </div>
            <div className="hero-scroll"><span className="scroll-line" /><span>Explore the platform</span><ArrowDown size={14} /></div>
          </div>
          <div className="hero-visual" ref={heroVisualRef} role="img" aria-label="An illustrated project brief ready for student work">
            <div className="hero-orbit hero-orbit--outer" aria-hidden="true" />
            <div className="hero-orbit hero-orbit--inner" aria-hidden="true" />
            <div className="hero-artifact" ref={artifactRef} aria-hidden="true">
              <span className="artifact-shadow" />
              <span className="scroll-rod scroll-rod--top"><i /><b /></span>
              <span className="scroll-paper"><span className="scroll-edge" /><span className="scroll-characters" lang="ja">学<br />び<br />創</span><span className="scroll-inscription">PROJECT BRIEF / 02</span><span className="scroll-stamp">学</span></span>
              <span className="scroll-rod scroll-rod--bottom"><i /><b /></span>
              <span className="artifact-light" />
            </div>
            <span className="visual-caption visual-caption--left">PROJECT BRIEF<br /><b>MISSION 02 / OPEN</b></span>
            <span className="visual-caption visual-caption--right">STUDENT WORK<br /><b>READY FOR REVIEW</b></span>
          </div>
        </div>
        <div className="hero-bottomline"><span>MISSION 02 <i>—</i> PROJECT MENTORSHIP</span><span>LEARN · BUILD · IMPROVE <b>✳</b></span></div>
      </section>

      <LycorisSpecimen
        id="specimen"
        className="lycoris-archive"
        name="PROJECT"
        coverTitle="IDEAS IN ACTION"
        coverLabel="Hidden Scroll"
        studio="PROJECT STUDIO"
        year="MISSION 02"
        description="Academic projects · Contextual feedback · Continuous improvement."
        specs={[
          'Academic project workspaces',
          'Versioned research documents',
          'Contextual rubric assessment',
          'Evidence-linked recommendations',
          'Progress across project versions',
        ]}
        tagline={[
          { text: 'Ideas' },
          { text: 'become', small: true },
          { text: 'projects' },
          { text: 'and shared learning', small: true },
        ]}
        multilingual="学·創·評"
        ligatureWord="Learning"
        links={[
          { label: 'EXPLORE THE WORKFLOW', href: '#rites' },
          { label: 'HOW ASSESSMENT WORKS', href: '#details' },
        ]}
        fontFamily={'"Cormorant Garamond", "Noto Serif JP", Georgia, serif'}
        fontHref={null}
        ink="#10080C"
        bone="#F1E8D5"
        crimson="#B51226"
        height="100svh"
        florets={6}
        alive={false}
        staticView
      />

      <section id="mission-intro" className="archive-intro section-dark">
        <div className="intro-sumi" aria-hidden="true">創</div>
        <div className="section-shell intro-grid">
          <div className="intro-label" data-reveal><span className="section-index">I / THE APPROACH</span><span className="brush-divider" /><span className="vertical-note" lang="ja">学び、創る</span></div>
          <div className="intro-main" data-reveal>
            <p className="eyebrow eyebrow-gold">A clear path from idea to feedback</p>
            <h2 className="editorial-heading">Learning grows<br />when ideas meet <em>good feedback.</em></h2>
            <div className="intro-bottom">
              <p>Students build projects independently or with collaborators, document their research, and receive context-aware guidance. Project Studio connects evidence, assessment, and improvement across each version.</p>
              <a className="text-link" href="#rites">View the project workflow <ArrowDownRight size={17} /></a>
            </div>
          </div>
        <div className="intro-coordinate" aria-hidden="true"><span>ASK</span><small>QUESTIONS<br />ARE AN INVITATION</small></div>
        </div>
      </section>

      <section id="rites" className="rites-section section-paper">
        <div className="section-shell">
          <div className="section-heading-row" data-reveal>
            <div><p className="eyebrow eyebrow-red">A student project, step by step</p><h2 className="section-heading">From first idea<br /><em>to thoughtful review.</em></h2></div>
            <p className="section-heading-note">Define the context.<br />Build with evidence.<br />Reflect and improve.</p>
          </div>
          <div className="rites-grid">
            {rites.map((rite) => (
              <article id={`rite-${rite.slug}`} className={`rite-card ${rite.tone}`} data-reveal key={rite.index}>
                <div className="rite-card-top"><span>{rite.index}</span><span className="rite-kanji">{rite.number}</span></div>
                <div className="rite-card-body"><span className="rite-seal" aria-hidden="true">{rite.number}</span><p className="rite-note">{rite.note}</p><h3>{rite.title}</h3><p className="rite-copy">{rite.copy}</p></div>
                <a href="#details" className="rite-link" aria-label={`Read project workflow details: ${rite.title}`}><span>Explore this step</span><ArrowUpRight size={16} /></a>
              </article>
            ))}
          </div>
          <div className="paper-colophon"><span>一歩ずつ、学びをつくる</span><span>FROM FIRST IDEA TO USEFUL FEEDBACK <b>✳</b></span></div>
        </div>
      </section>

      <section id="details" className="details-section section-dark">
        <div className="details-architecture" aria-hidden="true"><span /><span /><span /><span /><span /></div>
        <div className="section-shell details-shell">
          <div className="details-copy" data-reveal>
            <p className="eyebrow eyebrow-gold"><span className="eyebrow-line" /> II / ASSESSMENT</p>
            <h2 className="editorial-heading">Make learning visible<br /><em>through meaningful work.</em></h2>
            <p className="details-description">Students document project versions and receive advisory AI evaluation against criteria adapted to their academic level, domain, objectives, and constraints.</p>
            <a className="button button-outline" href="#closing"><span>Start a project</span><ArrowUpRight size={17} /></a>
          </div>
          <div className="dispatch-card" data-reveal>
            <div className="dispatch-card-head"><span>PROJECT WORKFLOW / 02</span><span className="dispatch-seal">学</span></div>
            <a className="dispatch-row" href="#rite-assemble"><span>01</span><div><b>Create an individual workspace</b><small>Invite collaborators when shared work would help.</small></div><ArrowUpRight size={15} /></a>
            <a className="dispatch-row" href="#rite-imagine"><span>02</span><div><b>Develop your project across versions</b><small>Document objectives, constraints, research and implementation.</small></div><ArrowUpRight size={15} /></a>
            <a className="dispatch-row" href="#rite-create"><span>03</span><div><b>Use advisory, evidence-linked feedback</b><small>Build a practical improvement plan from your project evidence.</small></div><ArrowUpRight size={15} /></a>
            <div className="dispatch-card-foot"><span>LEARN. MAKE. SHARE.</span><span>始めよう <b>→</b></span></div>
          </div>
        </div>
      </section>

      <section id="closing" className="closing-section">
        <div className="closing-sun" aria-hidden="true" />
        <div className="closing-content" data-reveal>
          <span className="closing-kanji" lang="ja">始</span>
          <p className="eyebrow eyebrow-gold">Your next project starts here</p>
          <h2>Build something meaningful<br /><em>and learn from the review.</em></h2>
          <Link className="button button-primary button-large" to="/studio"><span>Open your project workspace</span><ArrowUpRight size={18} /></Link>
        </div>
        <div className="closing-bottom"><span>PROJECT STUDIO / CONTINUOUS PROJECT MENTORSHIP</span><span>YOUR NEXT IDEA STARTS HERE <b>✳</b></span></div>
      </section>

      <footer className="archive-footer"><a className="footer-brand" href="#top"><span className="brand-seal"><ScrollText size={17} /></span><span>PROJECT STUDIO — MISSION 02</span></a><span>Every project is an opportunity to learn.</span><a href="#mission" className="back-top">Back to Home ↑</a></footer>

    </main>
    <CinematicPrologue open={introVisible} onFinish={onFinishIntro} />
    </>
  )
}
