// A stack of data tiles with an isometric column chart.
export function Illustration() {
  return (
    <svg className="art" viewBox="0 0 560 330" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id="plate" x2=".86" y2=".7">
          <stop stopColor="#fff" />
          <stop offset="1" stopColor="#dcf6ef" />
        </linearGradient>
        <linearGradient id="lip">
          <stop stopColor="#8ad7c7" />
          <stop offset=".5" stopColor="#b9ede1" />
          <stop offset=".52" stopColor="#69c1b3" />
          <stop offset="1" stopColor="#90dace" />
        </linearGradient>
        <linearGradient id="column" x2=".12" y2=".98">
          <stop stopColor="#11c7a3" />
          <stop offset="1" stopColor="#06776f" />
        </linearGradient>
        <filter id="shadow" x="-50%" y="-100%" width="200%" height="300%">
          <feGaussianBlur stdDeviation="13" />
        </filter>
      </defs>
      <g stroke="#8ccdc1" strokeWidth="1.25" strokeLinejoin="round">
        <path
          d="M15 215l110-55 75 37M337 218l92 46 110-55M57 127l91 46M380 154l93-47 63 32M53 299l88-44 68 34M340 294l52-26"
          strokeDasharray="4 5"
        />
        <path d="M10 175l61 31 65-32M422 182l52 26 66-33M280 64l-65-32-82 41" />
      </g>
      {[
        [71, 206],
        [473, 107],
        [539, 175],
        [141, 255],
        [429, 264],
        [133, 73],
      ].map(([x, y]) => (
        <g key={x} transform={'translate(' + x + ' ' + y + ')'}>
          <ellipse rx="11" ry="6" fill="white" stroke="#7ecbb9" />
          <ellipse rx="5" ry="3" fill="#18ad94" />
        </g>
      ))}
      <ellipse cx="278" cy="249" rx="134" ry="42" fill="#075147" opacity=".21" filter="url(#shadow)" />
      {[63, 31, 0].map((dy, i) => (
        <g key={dy} transform={'translate(0 ' + dy + ')'} strokeLinejoin="round" stroke="#5dbba9">
          <path
            d="M128 154v15q0 6 10 11l129 65q12 6 25 0l129-65q10-5 10-11v-15"
            fill={i === 1 ? '#0a9e8a' : 'url(#lip)'}
          />
          <path
            d="M138 144l129-65q12-6 25 0l129 65q20 10 0 20l-129 65q-13 6-25 0l-129-65q-20-10 0-20Z"
            fill="url(#plate)"
          />
          <path d="M374 194l29-15" stroke="#fff" strokeWidth="3" strokeLinecap="round" />
        </g>
      ))}
      <g stroke="#a2dcd3" strokeWidth=".8">
        {[-48, -24, 0, 24, 48].map((n) => (
          <path
            key={n}
            d="M179 154l102 51M281 103l102 51"
            transform={'translate(' + n + ' ' + -n / 2 + ')'}
          />
        ))}
      </g>
      {[
        [208, 170, 44],
        [257, 193, 90],
        [306, 168, 74],
        [355, 144, 125],
      ].map(([x, y, h], i) => (
        <g key={x} transform={'translate(' + x + ' ' + y + ')'}>
          <path
            d={'M-19 -10V-' + (h + 10) + 'l19-10 19 10V-10L0 0Z'}
            fill="url(#column)"
            opacity={[0.56, 0.92, 0.74, 1][i]}
          />
          <path d={'M0 0v-' + h + 'l19-10v' + h + 'Z'} fill="#004c4b" opacity=".26" />
          <path transform={'translate(0 -' + h + ')'} d="M-19 -10L0 -20l19 10L0 0Z" fill="#5ee0bd" />
        </g>
      ))}
      <path d="M161 124l89-80 51 24 24-27" stroke="#087d72" strokeWidth="3" strokeLinecap="round" />
      {[
        [161, 124],
        [250, 44],
        [301, 68],
        [325, 41],
      ].map(([cx, cy]) => (
        <circle key={cx} cx={cx} cy={cy} r="5" stroke="#087d72" strokeWidth="2.5" fill="white" />
      ))}
    </svg>
  )
}
