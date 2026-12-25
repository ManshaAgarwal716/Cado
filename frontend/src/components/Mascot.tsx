type Props = { size?: 'small' | 'medium' | 'large'; className?: string }

export default function Mascot({ size = 'medium', className = '' }: Props) {
  return <svg className={`mascot mascot-${size} ${className}`} viewBox="0 0 240 270" role="img" aria-label="Cado the smiling avocado">
    <defs><linearGradient id="skin" x1="0" y1="0" x2="1" y2="1"><stop stopColor="#8bb95b"/><stop offset="1" stopColor="#426e42"/></linearGradient><linearGradient id="flesh" x1="0" y1="0" x2="1" y2="1"><stop stopColor="#f7f4ae"/><stop offset="1" stopColor="#dce996"/></linearGradient><radialGradient id="pit"><stop stopColor="#c98c5e"/><stop offset="1" stopColor="#955f3b"/></radialGradient></defs>
    <ellipse cx="120" cy="254" rx="71" ry="10" fill="#476a45" opacity=".12"/>
    <path d="M65 226q-12 26 9 29h13q12-4 8-23M145 232q-3 22 9 23h13q21-3 8-29" fill="#654b36"/>
    <path d="M52 148Q59 112 80 56C91 27 105 17 120 17s29 10 40 39c21 56 28 92 34 116 9 47-24 76-74 76S37 219 46 172Z" fill="url(#skin)" stroke="#416b43" strokeWidth="5"/>
    <path d="M61 155Q67 118 88 60c10-26 21-34 32-34s22 8 32 34c21 58 27 95 29 117 5 35-20 60-61 60s-66-25-61-60Z" fill="url(#flesh)"/>
    <path d="M46 168q-20-1-21 24c0 9 17 13 31-8M194 168q20-1 21 24c0 9-17 13-31-8" fill="#6c8e4b" stroke="#416b43" strokeWidth="4" strokeLinecap="round"/>
    <ellipse cx="120" cy="178" rx="45" ry="48" fill="url(#pit)" stroke="#865635" strokeWidth="4"/>
    <ellipse cx="99" cy="155" rx="13" ry="7" fill="#e3ac7e" opacity=".35" transform="rotate(-25 99 155)"/>
    <path d="M79 89q10-9 22-3M139 86q12-6 22 3" fill="none" stroke="#42523b" strokeWidth="4" strokeLinecap="round"/>
    <ellipse cx="93" cy="107" rx="6" ry="9" fill="#26372d"/><ellipse cx="147" cy="107" rx="6" ry="9" fill="#26372d"/>
    <circle cx="95" cy="104" r="2" fill="white"/><circle cx="149" cy="104" r="2" fill="white"/>
    <ellipse cx="75" cy="121" rx="10" ry="5" fill="#eda7a0" opacity=".7"/><ellipse cx="165" cy="121" rx="10" ry="5" fill="#eda7a0" opacity=".7"/>
    <path d="M110 119q10 11 20 0" fill="none" stroke="#394335" strokeWidth="4" strokeLinecap="round"/>
    <path d="M90 42q12-16 26-13" fill="none" stroke="white" strokeWidth="5" opacity=".33" strokeLinecap="round"/>
  </svg>
}
