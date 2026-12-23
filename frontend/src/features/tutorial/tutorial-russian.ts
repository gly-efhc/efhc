// OWNER-approved 44-step Russian canon and common route for every guided edition.
// The historical ru-guided-manual storage key stays stable for existing device progress.
import copy from "./tutorial-russian-copy.json";
export const RUSSIAN_TUTORIAL_STEPS = ["welcome","profile","name","photo","globalId","settings","templates","balance","balanceDetails","mainBalance","bonusBalance","panelsNav","panelPurpose","tasksNav","tasks","referralsNav","referrals","socialInvite","myReferrals","walletNav","wallet","deposit","hub","activ","vip","portfolio","activePanels","archivePanels","energyNav","energy","level","exchangeNav","exchange","exchangeMax","exchangeSubmit","withdrawNav","withdraw","withdrawSubmit","requests","history","ranks","faqNav","faqHelp","finish"] as const;
export type RussianTutorialStep = (typeof RUSSIAN_TUTORIAL_STEPS)[number];
export type TutorialTarget = {path?:string; section?:string; selector?:string; emptyProbe?:string; portfolio?:"active"|"archive"; highlightPaddingY?:number;highlightThrough?:string;outline?:false;selectors?:readonly string[]};
export const RUSSIAN_TUTORIAL_TARGETS: Record<RussianTutorialStep,TutorialTarget> = {
  "welcome": {},
  "profile": {
    "selector": ".efhc-game-header_profile"
  },
  "name": {
    "path": "/web-profile",
    "selector": "[data-tutorial-username-preview=\"true\"] input"
  },
  "photo": {
    "path": "/web-profile",
    "selector": "[data-profile-avatar-entry=\"settings\"]"
  },
  "globalId": {
    "path": "/web-profile",
    "selector": "[data-tutorial-global-id-label=\"true\"][data-tutorial-visual-preview=\"true\"]",
    "highlightPaddingY": 4,
    "outline": false
  },
  "settings": {
    "path": "/web-profile",
    "selector": "[data-profile-settings-entry=\"interface-card\"]"
  },
  "templates": {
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
    "selector": "[data-panel-activation-cta=\"100-efhc\"]"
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
  "socialInvite": {
    "path": "/referrals",
    "selector": "[data-referral-share-grid=\"social\"]",
    "selectors": ["[data-referral-share-grid=\"social\"] [data-referral-action=\"share-link\"]"]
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
  "activ": {
    "selector": "[data-header-theme-owned=\"statuses\"] [data-status=\"activ\"]",
    "outline": false
  },
  "vip": {
    "selector": "[data-header-theme-owned=\"statuses\"] [data-status=\"vip\"]",
    "outline": false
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
    "selector": ".efhc-energy-stage"
  },
  "level": {
    "path": "/",
    "selector": ".efhc-energy-progress-track[data-progress-canon=\"true\"]"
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
    "selector": "[data-history-filters=\"bank-pages\"]",
    "selectors": ["[data-profile-tab=\"history\"]","[data-history-filters=\"bank-pages\"] [data-history-filter]"]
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
    "selector": ".efhc-faq-search-control > div:first-child"
  },
  "finish": {
    "path": "/"
  }
};
export const RUSSIAN_TUTORIAL_COPY=copy;
export const RUSSIAN_TUTORIAL_VERSION="ru-guided-manual";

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
