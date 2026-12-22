// OWNER-approved 46-step Russian TEST edition. The legacy language editions remain unchanged.
import copy from "./tutorial-russian-copy.json";
export const RUSSIAN_TUTORIAL_STEPS = ["welcome","profile","name","photo","globalId","settings","templates","themes","saveAppearance","balance","balanceDetails","mainBalance","bonusBalance","panelsNav","panelPurpose","tasksNav","tasks","referralsNav","referrals","myReferrals","walletNav","wallet","deposit","hub","activation","activ","portfolio","activePanels","archivePanels","energyNav","energy","level","vip","exchangeNav","exchange","exchangeMax","exchangeSubmit","withdrawNav","withdraw","withdrawSubmit","requests","history","ranks","faqNav","faqHelp","finish"] as const;
export type RussianTutorialStep = (typeof RUSSIAN_TUTORIAL_STEPS)[number];
export type TutorialTarget = {path?:string; section?:string; selector?:string; emptyProbe?:string; portfolio?:"active"|"archive"};
export const RUSSIAN_TUTORIAL_TARGETS: Record<RussianTutorialStep,TutorialTarget> = {
  "welcome": {},
  "profile": {
    "selector": ".efhc-game-header_profile"
  },
  "name": {
    "path": "/web-profile",
    "selector": ".efhc-profile-name-row"
  },
  "photo": {
    "path": "/web-profile",
    "selector": "[data-profile-avatar-entry=\"settings\"]"
  },
  "globalId": {
    "path": "/web-profile",
    "selector": ".efhc-profile-global-id"
  },
  "settings": {
    "path": "/web-profile",
    "selector": "[data-profile-settings-entry=\"interface-card\"]"
  },
  "templates": {
    "path": "/web-profile",
    "selector": ".efhc-interface-customization-button"
  },
  "themes": {
    "path": "/web-profile",
    "selector": "[data-color-theme-control=\"true\"]"
  },
  "saveAppearance": {
    "path": "/web-profile",
    "selector": ".efhc-interface-customization-button"
  },
  "balance": {
    "selector": "[data-balance-scope=\"global-header\"]"
  },
  "balanceDetails": {
    "path": "/web-profile",
    "selector": "[data-profile-tab=\"history\"]"
  },
  "mainBalance": {
    "path": "/web-profile",
    "section": "history",
    "selector": "[data-balance-asset=\"EFHCm\"]"
  },
  "bonusBalance": {
    "path": "/web-profile",
    "section": "history",
    "selector": "[data-balance-asset=\"EFHCb\"]"
  },
  "panelsNav": {
    "selector": "[data-nav-key=\"nav.panels\"]"
  },
  "panelPurpose": {
    "path": "/panels",
    "selector": "[data-tutorial-panel-price=\"true\"], [data-panel-activation-cta=\"100-efhc\"]"
  },
  "tasksNav": {
    "selector": "[data-nav-key=\"nav.tasks\"]"
  },
  "tasks": {
    "path": "/tasks",
    "selector": "[data-task-card=\"earning\"]"
  },
  "referralsNav": {
    "selector": "[data-nav-key=\"nav.referrals\"]"
  },
  "referrals": {
    "path": "/referrals",
    "selector": "[data-referral-action=\"copy-link\"]"
  },
  "myReferrals": {
    "path": "/referrals",
    "selector": "[data-referrals-my-entrypoint=\"canonical\"]"
  },
  "walletNav": {
    "selector": "[data-action=\"Wallet\"]"
  },
  "wallet": {
    "path": "/web-profile",
    "section": "wallet",
    "selector": "[data-wallet-provider-action=\"connect\"]"
  },
  "deposit": {
    "selector": "[data-action=\"Deposit\"]"
  },
  "hub": {
    "selector": "[data-action=\"HUB\"]"
  },
  "activation": {
    "path": "/panels",
    "selector": "[data-panel-activation-cta=\"100-efhc\"]"
  },
  "activ": {
    "selector": "[data-header-theme-owned=\"statuses\"] [data-status=\"activ\"]"
  },
  "portfolio": {
    "path": "/panels",
    "selector": "[data-panels-portfolio-entrypoint=\"canonical\"]"
  },
  "activePanels": {
    "path": "/panels/portfolio",
    "selector": "[data-panels-tab-button=\"active\"]",
    "portfolio": "active"
  },
  "archivePanels": {
    "path": "/panels/portfolio",
    "selector": "[data-panels-tab-button=\"archive\"]",
    "portfolio": "archive"
  },
  "energyNav": {
    "selector": "[data-nav-key=\"nav.energy\"]"
  },
  "energy": {
    "path": "/",
    "selector": ".efhc-energy-stage_body"
  },
  "level": {
    "path": "/",
    "selector": ".efhc-energy-stage_progress-zone"
  },
  "vip": {
    "selector": "[data-header-theme-owned=\"statuses\"] [data-status=\"vip\"]"
  },
  "exchangeNav": {
    "selector": "[data-nav-key=\"nav.exchange\"]"
  },
  "exchange": {
    "path": "/exchange",
    "selector": "[data-exchange-amount-input=\"kwh\"]"
  },
  "exchangeMax": {
    "path": "/exchange",
    "selector": "[data-exchange-max-action=\"true\"]"
  },
  "exchangeSubmit": {
    "path": "/exchange",
    "selector": "[data-exchange-submit-action=\"true\"]"
  },
  "withdrawNav": {
    "path": "/exchange",
    "selector": "[data-exchange-withdraw-entrypoint=\"restored-canonical\"]"
  },
  "withdraw": {
    "path": "/withdraw",
    "selector": "[data-withdraw-amount-input=\"efhcm-main-only\"]"
  },
  "withdrawSubmit": {
    "path": "/withdraw",
    "selector": "[data-withdraw-action=\"create\"]"
  },
  "requests": {
    "path": "/withdraw",
    "selector": "[data-withdraw-filter-trigger=\"true\"]"
  },
  "history": {
    "path": "/web-profile",
    "section": "history",
    "selector": ".efhc-history-section-head"
  },
  "ranks": {
    "selector": "[data-nav-key=\"nav.ranks\"]"
  },
  "faqNav": {
    "path": "/ranks",
    "selector": "[data-action=\"FAQ\"]"
  },
  "faqHelp": {
    "path": "/faq",
    "selector": ".efhc-faq-search-zone input"
  },
  "finish": {
    "path": "/"
  }
};
export const RUSSIAN_TUTORIAL_COPY=copy;
export const RUSSIAN_TUTORIAL_DELAY_MS=10_000;
export const RUSSIAN_TUTORIAL_VERSION="ru-guided";

type RussianProgress={step:RussianTutorialStep;status:"active"|"finished"};
const memory=new Map<string,RussianProgress>();
const validOwner=(owner:string|null):owner is string=>!!owner&&/^[0-9]{10}$/.test(owner)&&owner!=="0000000000";
const key=(owner:string)=>"efhc.tutorial."+RUSSIAN_TUTORIAL_VERSION+"."+owner;
export function readRussianTutorialProgress(owner:string|null):RussianProgress|null {
  if(!validOwner(owner))return null;
  try {
    const raw=window.localStorage.getItem(key(owner));
    if(raw){
      const value=JSON.parse(raw) as RussianProgress;
      if(RUSSIAN_TUTORIAL_STEPS.includes(value.step)&&["active","finished"].includes(value.status))return value;
    }
  }catch{/* Session fallback. */}
  return memory.get(owner)??null;
}
export function writeRussianTutorialProgress(owner:string|null,step:RussianTutorialStep,status:RussianProgress["status"]){
  if(!validOwner(owner))return;
  const value={step,status};memory.set(owner,value);
  try{window.localStorage.setItem(key(owner),JSON.stringify(value));}catch{/* Session fallback. */}
}
