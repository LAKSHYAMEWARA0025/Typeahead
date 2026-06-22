/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      // Typeahead-HLD palette (card-catalog look) — warm paper & ink, library blue, archive red.
      colors: {
        paper: "#F4EFE6",
        card: "#FBF8F2",
        ink: "#23201B",
        "muted-ink": "#6B6356",
        rule: "#C7BBA6",
        "rule-strong": "#A99C84",
        blue: "#2D4A6B",
        "blue-tint": "#2D4A6B26",
        stamp: "#9E3B2E",
      },
      fontFamily: {
        // Inter is the default body face; Fraunces is reserved for titles only.
        sans: ['"Inter Variable"', "system-ui", "sans-serif"],
        display: ['"Fraunces Variable"', "Georgia", "serif"],
        mono: ['"Spline Sans Mono Variable"', "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
}
