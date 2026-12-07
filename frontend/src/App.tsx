import { Navigate, Route, Routes } from 'react-router'

import { AuthProvider } from './auth/AuthProvider'
import { useAuth } from './auth/auth-context'
import { AppLayout } from './components/AppLayout'
import { Skeleton } from './components/Skeleton'
import { ToastProvider } from './components/Toast'
import ContainerDetail from './pages/ContainerDetail'
import Agent from './pages/Agent'
import Containers from './pages/Containers'
import FindingDetail from './pages/FindingDetail'
import Findings from './pages/Findings'
import History from './pages/History'
import HostPage from './pages/Host'
import LoadError from './pages/LoadError'
import Overview from './pages/Overview'
import Profile from './pages/Profile'
import SignIn from './pages/SignIn'
import Setup from './pages/Setup'
import SetupAi from './pages/SetupAi'
import Settings from './pages/Settings'

function AppRoutes() {
  const { state } = useAuth()

  switch (state.status) {
    case 'loading':
      // Not yet known whether the shell or the sign-in page comes next: a neutral box of lines in
      // the middle, as the design system asks for a page load (a Skeleton, not a spinner).
      return (
        <div className="page-center">
          <Skeleton className="page-center-box" variant="text" lines={3} label="Connecting to Vegapunk" />
        </div>
      )
    case 'error':
      return <LoadError />
    case 'needs-setup':
      return (
        <Routes>
          <Route path="/setup" element={<Setup />} />
          <Route path="*" element={<Navigate to="/setup" replace />} />
        </Routes>
      )
    case 'signed-out':
      return (
        <Routes>
          <Route path="/sign-in" element={<SignIn />} />
          <Route path="*" element={<Navigate to="/sign-in" replace />} />
        </Routes>
      )
    case 'signed-in':
      return (
        <Routes>
          <Route element={<AppLayout />}>
            <Route path="/" element={<Overview />} />
            <Route path="/agent" element={<Agent />} />
            <Route path="/agent/history" element={<History />} />
            <Route path="/containers" element={<Containers />} />
            <Route path="/containers/:name" element={<ContainerDetail />} />
            <Route path="/hosts/:host" element={<HostPage />} />
            <Route path="/findings" element={<Findings />} />
            <Route path="/findings/:id" element={<FindingDetail />} />
            {/* Prompts moved into Settings (2026-12-03); old links still work. */}
            <Route path="/prompts" element={<Navigate to="/settings?tab=prompts" replace />} />
            <Route path="/profile" element={<Profile />} />
            <Route path="/settings" element={<Settings />} />
          </Route>
          <Route path="/setup/ai" element={<SetupAi />} />
          {/* Right after the account is created the person is still on /setup: step 2 is next. */}
          <Route path="/setup" element={<Navigate to="/setup/ai" replace />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      )
  }
}

export default function App() {
  return (
    <AuthProvider>
      {/* Once, outside the shell, so any page can raise a toast and the stack floats over it. */}
      <ToastProvider>
        <AppRoutes />
      </ToastProvider>
    </AuthProvider>
  )
}
