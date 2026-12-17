import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/inter';
import App from './App';
import './styles/index.css';

// The shell reports the OS so styles can make room for macOS window buttons.
const platform = window.privia?.platform;
if (platform) document.documentElement.dataset.platform = platform;

const container = document.getElementById('root');
if (!container) throw new Error('The #root element is missing from index.html');

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
