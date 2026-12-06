import { Suspense, lazy } from 'react';
import { BrowserRouter, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { Toaster } from 'react-hot-toast';
import { Activity, BarChart3, CandlestickChart, Clock3, Gauge, History, Settings2, Sparkles, Calculator } from 'lucide-react';
import DisclaimerBanner from './components/DisclaimerBanner';
import GlobalFreshnessBanner from './components/GlobalFreshnessBanner';
import SearchBar from './components/SearchBar';

const Dashboard = lazy(() => import('./pages/Dashboard'));
const Analysis = lazy(() => import('./pages/Analysis'));
const Options = lazy(() => import('./pages/Options'));
const SignalHistory = lazy(() => import('./pages/SignalHistory'));
const Backtest = lazy(() => import('./pages/Backtest'));
const Paper = lazy(() => import('./pages/Paper'));
const Settings = lazy(() => import('./pages/Settings'));
const Charges = lazy(() => import('./pages/Charges'));

const NAV = [
  { to: '/', label: 'Overview', icon: Gauge, end: true },
  { to: '/#scanner', label: 'AI Scanner', icon: Sparkles },
  { to: '/history', label: 'Signal history', icon: History },
  { to: '/paper', label: 'Paper portfolio', icon: BarChart3 },
  { to: '/backtest', label: 'Backtesting', icon: Activity },
  { to: '/settings', label: 'Settings', icon: Settings2 },
  { to: '/charges', label: 'Charges', icon: Calculator },
];

function LoadingFallback() {
  return <div className="loading-panel"><span className="loading-dot" />Loading workspace</div>;
}

function AnimatedRoutes() {
  const location = useLocation();
  return <div key={location.pathname} className="page-enter">
    <Suspense fallback={<LoadingFallback />}>
      <Routes>
        <Route path="/" element={<Dashboard />} />
        <Route path="/analysis/:symbol" element={<Analysis />} />
        <Route path="/options/:symbol" element={<Options />} />
        <Route path="/history" element={<SignalHistory />} />
        <Route path="/backtest" element={<Backtest />} />
        <Route path="/paper" element={<Paper />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/charges" element={<Charges />} />
      </Routes>
    </Suspense>
  </div>;
}

function Sidebar() {
  return <aside className="sidebar">
    <a className="brand" href="/" aria-label="AI Analyzer overview">
      <span className="brand-mark"><CandlestickChart size={21} /></span>
      <span><strong>AI Analyzer</strong><small>MARKET INTELLIGENCE</small></span>
    </a>
    <div className="nav-caption">WORKSPACE</div>
    <nav className="side-nav" aria-label="Main navigation">
      {NAV.map(({ to, label, icon: Icon, end }) => <NavLink key={label} to={to} end={end} className={({ isActive }) => `side-link${isActive ? ' active' : ''}`}>
        <Icon size={17} strokeWidth={1.8} /><span>{label}</span>{label === 'AI Scanner' && <span className="nav-tag">AI</span>}
      </NavLink>)}
    </nav>
    <div className="sidebar-bottom"><span className="status-dot" /><span>Analysis only</span><span className="sidebar-version">v1.0</span></div>
  </aside>;
}

export default function App() {
  return <BrowserRouter>
    <div className="app-shell">
      <Toaster position="top-right" toastOptions={{ style: { background: '#151f30', color: '#e2e8f0', border: '1px solid #29384e' } }} />
      <Sidebar />
      <div className="workspace">
        <header className="topbar">
          <div className="mobile-brand"><span className="brand-mark"><CandlestickChart size={19} /></span><strong>AI Analyzer</strong></div>
          <div className="global-search"><SearchBar /></div>
          <div className="topbar-meta"><span className="market-clock"><Clock3 size={14} /> NSE / BSE</span><span className="meta-divider" /><span className="market-state"><i /> Analysis workspace</span></div>
        </header>
        <main className="main-content">
          <GlobalFreshnessBanner />
          <div className="disclaimer-wrap"><DisclaimerBanner /></div>
          <AnimatedRoutes />
          <footer className="mt-8 border-t border-slate-800 py-4 text-center text-xs text-slate-400">
            Analysis only - not investment advice - signals are not guarantees of profit
          </footer>
        </main>
      </div>
      <nav className="mobile-nav" aria-label="Mobile navigation">
        {NAV.slice(0, 5).map(({ to, label, icon: Icon, end }) => <NavLink key={label} to={to} end={end} className={({ isActive }) => isActive ? 'mobile-link active' : 'mobile-link'}><Icon size={18} /><span>{label === 'Signal history' ? 'History' : label === 'Paper portfolio' ? 'Paper' : label === 'Backtesting' ? 'Tests' : label}</span></NavLink>)}
      </nav>
    </div>
  </BrowserRouter>;
}
