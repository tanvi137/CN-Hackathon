import { useCallback, useLayoutEffect, useState } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import Home from './pages/Home.jsx'
import LegacyStudentHistory from './pages/LegacyStudentHistory.jsx'
import JudgeDashboard from './pages/JudgeDashboard.jsx'
import AdminDashboard from './pages/AdminDashboard.jsx'
import { ProtectedStudentRoute, StudentSessionProvider } from './components/StudentSession.jsx'
import { InvitationAccept, StudentEntry, VerifyEmail } from './pages/StudioAccessPages.jsx'
import ProjectStudioHome, { ProjectWorkspaceRoute } from './pages/ProjectStudio.jsx'
import AdminStudio from './pages/AdminStudio.jsx'
import ProtectedLegacyAdmin from './components/ProtectedLegacyAdmin.jsx'
import { ForgotPassword, ResetPassword } from './pages/PasswordRecovery.jsx'

let prologueCompletedInDocument = false

function RestoreHomepagePosition() {
  const { pathname, hash, key } = useLocation()

  useLayoutEffect(() => {
    if (pathname === '/' && !hash) window.scrollTo({ top: 0, left: 0, behavior: 'instant' })
  }, [pathname, hash, key])

  return null
}

export default function App() {
  const [introVisible, setIntroVisible] = useState(() => !prologueCompletedInDocument)
  const finishIntro = useCallback(() => {
    prologueCompletedInDocument = true
    setIntroVisible(false)
  }, [])

  return (
    <>
    <RestoreHomepagePosition />
    <StudentSessionProvider>
    <Routes>
      <Route path="/" element={<Home introVisible={introVisible} onFinishIntro={finishIntro} />} />
      <Route path="/participant" element={<StudentEntry />} />
      <Route path="/studio" element={<ProtectedStudentRoute><ProjectStudioHome /></ProtectedStudentRoute>} />
      <Route path="/studio/projects/:projectId" element={<ProtectedStudentRoute><ProjectWorkspaceRoute /></ProtectedStudentRoute>} />
      <Route path="/participant/legacy" element={<ProtectedStudentRoute returnTo="/participant/legacy"><LegacyStudentHistory /></ProtectedStudentRoute>} />
      <Route path="/verify-email" element={<VerifyEmail />} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/reset-password" element={<ResetPassword />} />
      <Route path="/studio/invitations/accept" element={<InvitationAccept />} />
      <Route path="/judge" element={<JudgeDashboard />} />
      <Route path="/judge/assignments/:assignmentId" element={<JudgeDashboard />} />
      <Route path="/admin" element={<Navigate to="/admin/studio" replace />} />
      <Route path="/admin/studio" element={<AdminStudio />} />
      <Route path="/admin/legacy" element={<ProtectedLegacyAdmin><AdminDashboard /></ProtectedLegacyAdmin>} />
      <Route path="*" element={<Home introVisible={introVisible} onFinishIntro={finishIntro} />} />
    </Routes>
    </StudentSessionProvider>
    </>
  )
}
