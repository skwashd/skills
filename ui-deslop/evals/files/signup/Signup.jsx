import { useState } from "react";
import { IconSparkles } from "./icons";
import "./signup.css";

export default function Signup({ onSubmit }) {
  const [plan, setPlan] = useState("PLAN_TIER_2");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [termsOpen, setTermsOpen] = useState(false);

  return (
    <div className="page">
      <span className="eyebrow">Get started · Free trial · No stress</span>
      <h1 className="glow"><IconSparkles /> Bookkeeping, not bookkeeping</h1>
      <p className="lede">Join 12,400+ happy businesses saving 7x more time every week.</p>

      <form onSubmit={(e) => { e.preventDefault(); setConfirmOpen(true); }}>
        <input name="email" type="email" placeholder="Email" />
        <small>Enter your email address.</small>
        <input name="password" type="password" placeholder="Password" />
        <small>At least 12 characters, including a number.</small>
        <input name="abn" placeholder="ABN" />
        <small>11 digits, no spaces. Leave blank if you don't have one yet.</small>

        <div className="plans">
          {["PLAN_TIER_1", "PLAN_TIER_2"].map((p) => (
            <div key={p} className={p === plan ? "plan on" : "plan"} onClick={() => setPlan(p)}>
              {p}
            </div>
          ))}
        </div>
        <p className="fine">14 days free, then $29 a month plus GST until you cancel.</p>
        <button className="primary">Get me in!</button>
      </form>

      {confirmOpen && (
        <div role="dialog" className="modal">
          <h2>Ready for liftoff? 🚀</h2>
          <a onClick={() => setTermsOpen(true)}>Read the terms</a>
          <button onClick={onSubmit}>Submit</button>
          {termsOpen && <div role="dialog" className="modal">Terms go here</div>}
        </div>
      )}
    </div>
  );
}
