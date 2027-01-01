import 'react'
// Styles may set the page's own custom properties.
declare module 'react' { interface CSSProperties { [name: `--${string}`]: string | number | undefined } }
