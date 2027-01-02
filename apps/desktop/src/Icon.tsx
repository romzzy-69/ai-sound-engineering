const SHAPES = {
  play: <path d="M6 3.5v13l11-6.5z" fill="currentColor" stroke="none" />,
  pause: <path d="M5 4h3.5v12H5zM11.5 4H15v12h-3.5z" fill="currentColor" stroke="none" />,
  start: <path d="M5 4v12M16 4.5v11L7.5 10z" />,
  undo: <path d="M7.5 3.5 4 7l3.5 3.5M4 7h7.5a4.5 4.5 0 0 1 0 9H8" />,
  redo: <path d="M12.5 3.5 16 7l-3.5 3.5M16 7H8.5a4.5 4.5 0 0 0 0 9H12" />,
  split: <path d="M10 2.5v15M7 6.5H2.5v7H7M13 6.5h4.5v7H13" />,
  copy: <path d="M7 7h9.5v9.5H7zM13 7V3.5H3.5V13H7" />,
  bin: <path d="M3.5 5.5h13M8 5.5V3.5h4v2M5.5 5.5l.7 11h7.6l.7-11M8.5 8.5v5M11.5 8.5v5" />,
  toPlayhead: <path d="M15.5 3v14M3 10h8.5M8.5 6.5 12 10l-3.5 3.5" />,
  metronome: <path d="M7.5 3h5l3 14h-11zM5.700 12.500h8.600M10 12.500 15.500 5" />,
  sun: <path d="M10 6.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7M10 1.5v2M10 16.5v2M1.5 10h2M16.5 10h2M4 4l1.400 1.400M14.6 14.6 16 16M4 16l1.400-1.400M14.6 5.400 16 4" />,
  moon: <path d="M16.5 12A7 7 0 0 1 8 3.5a7 7 0 1 0 8.5 8.5z" />,
}
export const Icon = ({ name }: { name: keyof typeof SHAPES }) => (
  <svg className="icon" viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">{SHAPES[name]}</svg>
)
