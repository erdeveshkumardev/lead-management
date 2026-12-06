# Meta (Facebook / Instagram) Lead Ads: Setup Guide (Step 0 se)

Is guide ke baad Facebook/Instagram Lead Form ki leads apne aap CRM mein aayengi.
Ek Meta app **platform ke liye ek baar** banti hai (Super Admin). Har company phir **"Connect with Facebook"** dabakar apna Page jodti hai.

## Pehle ye samajh lo
- Lead Ad = Facebook/Instagram par aapka form. Jab koi bharta hai, Meta aapke server ko khabar deta hai (webhook), aur CRM Meta se lead ki details le leta hai.
- Iske liye Meta ki ek **Developer App** chahiye, jise permissions milte hain.
- **Development mode**: sirf wo log connect kar sakte hain jinka app mein role hai (Admin/Developer/Tester). Apne Page se testing ke liye kaafi.
- **Live mode**: kisi bhi company ka Page connect ho sake, iske liye Meta App Review + Business Verification chahiye (Part D).
- Meta ko **public HTTPS** address chahiye. `localhost` par webhook nahi chalega: server (jaise https://leadcrm.wagorbit.com) par chalao.

## Part A: Meta Developer account aur app
1. https://developers.facebook.com par us Facebook account se login karo jo aapke Page ka admin hai. "Get Started" se developer account banao (phone/email verify).
2. **My Apps > Create App**. Use case mein lead ads / "Other" > App type **Business** chuno. App ka naam do (jaise "LeadCRM"), contact email do.
3. App Dashboard > **App settings > Basic**:
   - **App ID** copy karo.
   - **App Secret** > Show, copy karo.
   - **App Domains** mein apna domain likho (leadcrm.wagorbit.com).
   - **Privacy Policy URL** daalo (Live mode ke liye zaroori hai).
4. **Add product**: "Webhooks" aur "Facebook Login for Business" (ya "Facebook Login") add karo.

## Part B: CRM mein Super Admin settings
1. Super Admin se login. Sidebar mein **Meta (Facebook) App** kholo.
2. App ID aur App Secret daalo. **Save**, phir **Test with Meta**. Hara message aaya to dono sahi hain.
3. Wahi page 3 addresses dikhata hai. Inhe Meta mein daalna hai:
   - **Webhook Callback URL** aur **Verify token**: Meta App > Webhooks > object **Page** chuno > Subscribe/Edit > Callback URL aur Verify token paste karo > Verify and Save. Phir Page ke `leadgen` field par **Subscribe** dabao.
   - **Valid OAuth Redirect URI**: Facebook Login for Business (ya Facebook Login) > Settings > "Valid OAuth Redirect URIs" mein paste karo, save karo.
4. Meta App > **App roles**: jin logon ko connect karna hai (apne aap ko aur testers ko) Admin/Tester add karo (Development mode mein ye zaroori hai).

## Part C: Company Admin: Page jodna
1. Company Admin login > **Company & API Settings > Integrations > Meta / Facebook Lead Ads**.
2. Toggle on karo (ya seedha) **Connect with Facebook** dabao.
3. Facebook khulega: login karo, **saari permissions allow karo**, apna Page chuno.
4. CRM par wapas aate hi Page ki list dikhegi. Page chuno > **Use this Page**. "Connected" dikhna chahiye.
5. **Test**: https://developers.facebook.com/tools/lead-ads-testing par apna Page chuno > Create lead > Track status. Kuch second mein CRM mein lead aani chahiye.
   Agar test lead nahi aaye: https://business.facebook.com/settings/leads-accesses par Page ke liye **CRM** mein apni app assign karo.

## Part D: Sab companies ke liye (Live mode)
Ye Meta ka process hai, CRM ke bahar:
1. App Dashboard > **App Review > Permissions and Features**: `leads_retrieval`, `pages_manage_ads`, `pages_manage_metadata`, `pages_read_engagement`, `pages_show_list` ke liye **Advanced access** request karo. Har permission ke liye screen recording (login > page chuno > lead aana) aur use ka description dena hota hai.
2. Approval ke baad Meta **Business Verification** maangta hai (company ke documents).
3. App Dashboard mein app ko **Live** karo.
Review mein kuch din se kuch hafte lag sakte hain.

## Agar chhote scale par bina review ke chalana ho
Company apni khud ki Meta app bana ke **Advanced: use your own Meta app (manual set-up)** use kar sakti hai (App Secret + Page Access Token paste). Signed webhook ke liye exact Facebook Page ID bhi configure karna zaroori hai. Shared OAuth connection ka Page manual route se import nahi hoga.

## Common problems
| Problem | Karan / Hal |
|---|---|
| "Connect with Facebook" disabled, amber message | Super Admin ne Meta App abhi save nahi ki (Part B). |
| Facebook mein "App not active" / "feature unavailable" | App Development mode mein hai aur aap App roles mein nahi hain. |
| Wapas aane par "sign-in could not be verified" | Wahi browser use karo jisme start kiya; 10 minute ke andar poora karo. |
| "No Facebook Page was found" | Us Facebook account ko Page par role chahiye aur login mein Page allow karo. Business Portfolio wale Page kabhi list mein nahi aate: tab manual set-up use karo. |
| Test lead nahi aayi | Webhook `leadgen` subscribe hai? Page par CRM access (Part C step 5)? Page "Connected" hai? |
| "Meta says: ... permission" | Permission ka App Review/Advanced access baaki hai (Part D). |
| Verify and Save fail | Callback URL/Verify token galat paste hua, ya server public HTTPS par nahi hai. |
| "already connected to another company" | Ek Page sirf ek company se jud sakta hai. Pehle wahan se Disconnect karo. |

## Security notes
- App Secret aur Page tokens encrypted store hote hain; kisi ko wapas dikhaye nahi jaate.
- Shared Meta integration ke Super Admin diagnostics mein Page/lead IDs aur processing status milte hain; customer contact details aur Graph payload nahi milte. Retry sirf original authorized Page-company connection ke liye hai. Purane/unmapped records ko naye tenant mein distribute nahi kiya ja sakta.
- Har notification Meta ke signature (App Secret se) se verify hoti hai.
- `backend/.env` kisi ko share mat karo (usme SECRET_KEY aur ENCRYPTION_KEYS hain).
