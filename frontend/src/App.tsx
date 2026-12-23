import { useQuery } from '@tanstack/react-query'
import { NavLink, Route, Routes } from 'react-router-dom'
import { api } from './api'
import Overview from './pages/Overview'
import RunPage from './pages/RunPage'
import ExceptionsPage from './pages/ExceptionsPage'
import MappingsPage from './pages/MappingsPage'
import DriftPage from './pages/DriftPage'
import DataPage from './pages/DataPage'
import EvalPage from './pages/EvalPage'

export default function App() {
  const health = useQuery({ queryKey: ['health'], queryFn: api.health, refetchInterval: 30000 })
  const open = useQuery({
    queryKey: ['exceptions-count'],
    queryFn: () => api.exceptions({ status: 'open', severity: 'error', limit: '1' }),
    refetchInterval: 15000,
  })
  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">Onboarding Portal<small>Customer data integration</small></div>
        <nav className="nav">
          <NavLink to="/" end>Sources &amp; runs</NavLink>
          <NavLink to="/exceptions">
            Exception queue {open.data && open.data.total > 0 && <span className="count">{open.data.total}</span>}
          </NavLink>
          <NavLink to="/mappings">Mapping versions</NavLink>
          <NavLink to="/drift">Schema drift</NavLink>
          <NavLink to="/data">Canonical data</NavLink>
          <NavLink to="/eval">Evaluation</NavLink>
        </nav>
        <div className="env">
          {health.data ? <>env: {health.data.env}<br />mapper: {health.data.mapper_mode}</> : health.isError ? 'API unreachable' : '...'}
        </div>
      </aside>
      <main>
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/runs/:id" element={<RunPage />} />
          <Route path="/exceptions" element={<ExceptionsPage />} />
          <Route path="/mappings" element={<MappingsPage />} />
          <Route path="/drift" element={<DriftPage />} />
          <Route path="/data" element={<DataPage />} />
          <Route path="/eval" element={<EvalPage />} />
        </Routes>
      </main>
    </div>
  )
}
