# उपयोगकर्ता गाइड — स्मार्ट ई-रोकड़ बही (खगड़िया)

## 1. लॉग इन
1. ऐप शुरू करें (`run_app.bat` या `run_app.sh`)।
2. बाईं साइडबार में **Username** और **Password** डालें।
3. तीन आरंभिक खाते env से बनते हैं: `clerk_khagaria`, `ao_khagaria`, `admin_khagaria`।
4. निष्क्रिय उपयोगकर्ता लॉग इन नहीं कर सकते।

## 2. दैनिक प्रविष्टि (Clerk / लिपिक)
1. **Digital Cashbook** खोलें।
2. नई प्राप्ति / भुगतान भरें (दिनांक, वाउचर, लेखा शीर्ष, राशि)।
3. **Draft** सहेजें या सीधे **Submit for approval** करें।
4. लॉक किए गए माह में नई प्रविष्टि नहीं हो सकती।

## 3. अनुमोदन (Accounts Officer)
1. **Drafts & Approvals** टैब में लंबित वाउचर देखें।
2. Approve / Reject करें। **स्वयं की बनाई प्रविष्टि अनुमोदित नहीं कर सकते।**
3. अनुमोदित प्रविष्टि लॉक हो जाती है; सुधार के लिए Correction entry बनाएँ।

## 4. बैंक आयात एवं मिलान
1. **Bank Import & Matching** → स्टेटमेंट अपलोड (CSV/Excel)।
2. बैंक लेआउट चुनें (SBI / PNB / BoB आदि)।
3. कॉलम मैपिंग जाँचें; गलत तारीखों की सूची दिखेगी।
4. Import के बाद Assisted Matching चलाएँ और **Confirm / Reject** करें (स्वतः कन्फर्म नहीं)।

## 5. माह लॉक
1. **Opening, Periods & Allotments** में अवधि स्थिति बदलें।
2. LOCKED माह में नई प्रविष्टि / सुधार अवरुद्ध।

## 6. बैकअप
1. Admin → **Backup & Restore**।
2. **Download SQLite backup** (sqlite backup API)।
3. Restore से पहले confirmation चेकबॉक्स आवश्यक; अमान्य फ़ाइल अस्वीकृत।

## 7. नया वित्तीय वर्ष
1. Admin → **Open new Financial Year**।
2. समापन शेष नई FY की प्रारंभिक शेष (अनुमोदन लंबित) बनते हैं।
3. बकाया अग्रिम आगे ले जाए जाते हैं। पुरानी FY देखी जा सकती है (selector)।

---

# User Guide — Smart e-Cashbook (Khagaria) [English]

## Login
Start the app, sign in from the sidebar with username/password. Initial accounts come from environment variables. Inactive users cannot log in.

## Daily entry
Clerk records receipts/payments in Digital Cashbook. Draft or submit for approval. Locked months reject new entries.

## Approvals
Accounts Officer approves/rejects pending vouchers. You cannot approve your own entry. Approved entries are locked; use a correction entry for adjustments.

## Bank import & matching
Upload CSV/Excel, pick bank layout, review column mapping and date errors, import, then confirm/reject assisted matches (never auto-confirmed).

## Month lock
AO/Admin can LOCK a period; locked months block new entries and corrections.

## Backup
Admin downloads a consistent SQLite backup or Excel export. Restore requires a valid cashbook database and explicit confirmation.

## New financial year
Admin opens the next FY; closing balances become unapproved opening balances; unsettled advances are carried forward. Old years remain selectable and viewable.
