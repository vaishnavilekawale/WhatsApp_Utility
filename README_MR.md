# WhatsApp Excel Sender - Marathi quick guide

## Run kasa karaycha
1. Python 3.10+ install kara.
2. **Windows:** `start_windows.bat` double-click kara. **Linux/Mac:** `./start_linux_mac.sh`
3. Browser madhe `http://127.0.0.1:5000` ughdel (pahilyanda install la thoda vel lagto).

## Vapar
1. **Settings > Link WhatsApp (scan QR)** - ekda. Phone madhe WhatsApp > Linked devices > QR scan kara.
2. Company number sathi Settings madhe Meta cha token ani Phone number ID taka > Test connection.
3. **New campaign:** Excel upload kara > preview paha > method nivda > Start.
4. Cancel kadhihi karta yeto. History madhe report (.xlsx) download kara.

## Excel columns
`SerialNo`, `MobileNumber`, `TextToRespond`, `FilePathToUpload` (optional - file cha poorn path,
jasa `C:\Users\Vaishnavi\Downloads\report.pdf`).

## Mahatvache
- Own number method unofficial ahe; jast ani vegat messages pathavlyas number block hou shakto.
  Delay `Settings` madhe ahe (4-8 sec). Motha batch asel tar Company number (API) vapra.
- Dashboard fakt tumchya PC var chalva. Token `config.yaml` madhe astoy, to GitHub var takun naka (`.gitignore` ne block kelay).

## Website (Render + Neon) var
- Render madhe `DASHBOARD_PASSWORD`, `DATABASE_URL` (Neon), `WA_HOSTED=1`, `APP_TZ=Asia/Kolkata` taka. Password shivay app suru hot nahi.
- Website var fakt **Company number (API)** chalto. Own number PC var chalva.
- PC cha file path server var chalat nahi: "Attachment files" madhe files upload kara ani Excel madhe fakt file cha **nav** lihaa (kinva https link).
