import styles from './HumanFigure.module.css'

export default function HumanFigure({ defaultMode }: { defaultMode: boolean }) {
  return (
    <figure className={styles.figure}>
      <div className={styles.topline}>
        <span>HUMAN / NUTRITION</span>
        <span>01 — OVERVIEW</span>
      </div>
      <div className={styles.diagram}>
        <svg viewBox="0 0 380 620" role="img" aria-label="人体营养需求示意图，不用于疾病诊断">
          <g className={styles.guides}>
            <path d="M190 20V600M35 120H345M35 270H345M35 420H345M35 570H345" />
            <ellipse cx="190" cy="300" rx="146" ry="260" />
          </g>
          <g className={styles.body}>
            <ellipse cx="190" cy="68" rx="34" ry="43" />
            <path d="M173 108L171 124Q146 131 127 141Q111 152 103 183L78 285Q73 308 69 334L60 379Q57 392 64 397Q70 400 74 388L85 359L83 388Q83 399 89 399Q96 399 97 386L103 349L133 251L142 211Q148 236 144 273L139 315Q134 340 142 364L151 435L154 510L147 567Q145 583 156 588L173 588Q184 587 181 577L174 562L178 501L182 429L190 369L198 429L202 501L206 562L199 577Q196 587 207 588L224 588Q235 583 233 567L226 510L229 435L238 364Q246 340 241 315L236 273Q232 236 238 211L247 251L277 349L283 386Q284 399 291 399Q297 399 297 388L295 359L306 388Q310 400 316 397Q323 392 320 379L311 334Q307 308 302 285L277 183Q269 152 253 141Q234 131 209 124L207 108" />
          </g>
          <g className={styles.contours}>
            <path d="M171 124Q190 136 209 124M145 168Q190 187 235 168M146 200Q166 215 190 204Q214 215 234 200M190 137V350M146 273Q190 291 234 273M139 315Q190 334 241 315M151 435L170 432M210 432L229 435M154 510L174 508M206 508L226 510M131 180L111 263M249 180L269 263" />
          </g>
          <g className={styles.markers}>
            <circle cx="190" cy="177" r="4" />
            <path d="M194 177H315L333 159" />
            <circle cx="190" cy="273" r="4" />
            <path d="M186 273H68L46 295" />
            <circle cx="190" cy="350" r="4" />
            <path d="M194 350H312L333 370" />
          </g>
          <g className={styles.labels}>
            <text x="281" y="151">
              ENERGY
            </text>
            <text x="19" y="311">
              PROTEIN
            </text>
            <text x="279" y="387">
              BALANCE
            </text>
          </g>
        </svg>
      </div>
      <figcaption>
        <strong>{defaultMode ? '默认，未个性化' : '健康需求示意'}</strong>
        <span>人体仅用于信息展示，不表示身体检查或诊断结果。</span>
      </figcaption>
    </figure>
  )
}
