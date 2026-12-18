(function(){
  const ICON={TEN:'🎾',SOC:'⚽',NCAAF:'🏈',NFL:'🏈',NBA:'🏀',NCAAB:'🏀',WNBA:'🏀',NHL:'🏒',MLB:'⚾',UFC:'🥊',MMA:'🥊',GOLF:'⛳',F1:'🏎️'};
  const ic=s=>ICON[String(s||'').toUpperCase()]||'🎯';
  const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const $2=v=>'$'+Number(v||0).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
  const $0=v=>{const n=Number(v||0);return '$'+n.toLocaleString(undefined, n < 10 ? {minimumFractionDigits:2,maximumFractionDigits:2} : {maximumFractionDigits:0});};
  const okDate=s=>{if(!s)return null;const d=new Date(s);return isNaN(d)?null:d};
  const tm=s=>{const d=okDate(s);return d?d.toLocaleDateString(undefined,{month:'short',day:'numeric'})+' · '+d.toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'}):'Time TBD'};
  const day=s=>{const d=okDate(s);return d?d.toLocaleDateString(undefined,{weekday:'short',month:'short',day:'numeric'}):'Date TBD'};
  const lgbLegPickText = l => {
    if (!l) return 'Pick';
    const tk = String(l.ticker || l.event_ticker || '').toUpperCase();
    const side = String(l.side || 'YES').toUpperCase();
    const rawLine = String(l.line || l.sub_title || l.strike_details || l.yes_sub_title || l.selection || l.team || '').trim();
    const rawClean = rawLine.replace(/^Reg\s*Time:\s*/i, '').replace(/^Full\s*Game:\s*/i, '').replace(/\s*\([A-Z0-9]+\s+(?:YES|NO)\)\s*$/i, '').trim();
    const isSoccerOrHockey = /(?:UEL|UECL|UCL|EPL|LALIGA|SERIEA|BUNDESLIGA|LIGUE1|EREDIVISIE|MLS|LIGAMX|BRASILEIRO|ALEAGUE|SOC|NHL)/i.test(tk) || /(?:EPL|LALIGA|SERIEA|BUNDESLIGA|LIGUE1|MLS|LIGAMX|SOCCER|NHL)/i.test(String(l.sport || ''));
    const unitWord = isSoccerOrHockey ? 'Goals' : 'Pts';

    // 1. Player Props (NBA/NFL/NHL/MLB/NCAAF) -> uniform "[Player] Under/Over X.5 [Stat]"
    const mPP = tk.match(/^KX(?:NBA|NFL|NCAAF|MLB|NHL)(PTS|REB|AST|3PT|GOAL|BLK|STL|REC|PASSYDS|RUSHYDS|RECYDS|ANYTD|2TD|TD)-[^-]+-([A-Z0-9]+)-(\d+(?:\.\d+)?)$/);
    if (mPP) {
      const statMap = {
        PTS: 'Pts', REB: 'Reb', AST: 'Ast', '3PT': '3PM', GOAL: 'Goals',
        BLK: 'Blk', STL: 'Stl', REC: 'Rec', PASSYDS: 'Pass Yds',
        RUSHYDS: 'Rush Yds', RECYDS: 'Rec Yds', ANYTD: 'TD', '2TD': 'TD', TD: 'TD'
      };
      const statLbl = statMap[mPP[1]] || mPP[1];
      const numVal = parseFloat(mPP[3]);
      const halfLine = Number.isInteger(numVal) ? (numVal - 0.5) : numVal;
      const dir = side === 'NO' ? 'U' : 'O';
      let pName = String(l.player_name || '').trim();
      if (!pName && rawClean) {
        const mName = rawClean.match(/^([^:]+):/);
        if (mName) pName = mName[1].replace(/^(?:UNDER|OVER)\s*\/\s*NO\s+/i, '').trim();
      }
      if (!pName) {
        const cleaned = mPP[2].replace(/^[A-Z]{2,3}/, '').replace(/\d+$/, '');
        if (cleaned.length >= 3) {
          pName = `${cleaned.charAt(0)}. ${cleaned.slice(1,2).toUpperCase()}${cleaned.slice(2).toLowerCase()}`;
        }
      }
      return pName ? `${pName} · ${dir}${halfLine} ${statLbl}` : `${dir}${halfLine} ${statLbl}`;
    }

    // 2. Game Totals -> uniform "Over/Under X.5 Goals|Pts"
    if (tk.includes('TOTAL') && !tk.includes('TEAMTOTAL')) {
      let strike = null;
      const mLineNum = rawClean.match(/(?:over|under)\s+(\d+(?:\.\d+)?)/i);
      if (mLineNum) {
        strike = parseFloat(mLineNum[1]);
      } else {
        const last = tk.split('-').pop();
        if (/^\d+(?:\.\d+)?$/.test(last)) {
          const v = parseFloat(last);
          strike = Number.isInteger(v) ? (v - 0.5) : v;
        }
      }
      if (strike !== null) {
        const dir = side === 'NO' ? 'Under' : 'Over';
        return `${dir} ${strike} ${unitWord}`;
      }
    }

    // 3. Spreads -> uniform "No [Team] -X.5" (for NO) or "[Team] -X.5" (for YES)
    if (tk.includes('SPREAD') || /wins\s+by\s+(?:over|more\s+than)/i.test(rawClean)) {
      let teamLbl = '';
      let pts = null;
      const mSp = rawClean.match(/^(.*?)\s+wins\s+by\s+(?:over|more\s+than)\s+(\d+(?:\.\d+)?)/i);
      if (mSp) {
        teamLbl = mSp[1].trim();
        pts = parseFloat(mSp[2]);
      } else {
        const last = tk.split('-').pop();
        const mTkSp = last.match(/^([A-Z]+)(\d+(?:\.\d+)?)$/);
        if (mTkSp) {
          teamLbl = mTkSp[1];
          const v = parseFloat(mTkSp[2]);
          pts = Number.isInteger(v) ? (v - 0.5) : v;
        }
      }
      if (teamLbl && pts !== null) {
        return side === 'NO' ? `No ${teamLbl} -${pts}` : `${teamLbl} -${pts}`;
      }
    }

    // 4. Moneylines / Double-Chance (*GAME*) -> uniform "No [Team] Win" (NO) or "[Team] ML" (YES)
    if (tk.includes('GAME')) {
      const lastCode = tk.split('-').pop();
      let subj = String(l.line || l.selection || l.yes_sub_title || '').trim()
        .replace(/\s*\([A-Z0-9]+\s+(?:YES|NO)\)\s*$/i, '')
        .replace(/\s+(?:wins?|to win)$/i, '')
        .trim();
      if (!subj || /@|\bvs\b/i.test(subj)) subj = lastCode;
      if (subj.toUpperCase() === 'TIE' || subj.toUpperCase() === 'DRAW') {
        return side === 'NO' ? 'No Draw' : 'Draw';
      }
      return side === 'NO' ? `No ${subj} Win` : `${subj} ML`;
    }

    // 5. Clean fallback for any other market type
    const m = String(l.matchup || l.title || '').trim().toLowerCase();
    const isMatchupName = (s) => {
      if (!s) return true;
      const str = String(s).trim().toLowerCase();
      if (!str) return true;
      if (m && (str === m || (m.length > 5 && str.length > 5 && (m.includes(str) || str.includes(m))))) {
        if (!/(?:over|under|spread|\+|\-|\bgoals?\b|\bpts\b|\bpoints\b|\bwin\b|\bwins\b|\breb\b|\bast\b|\b3pt\b|\brec\b|\byds\b|\btd\b)/i.test(str)) return true;
      }
      return false;
    };
    const candidates = [rawClean, l.line, l.prop_name, l.pick, l.selection, l.team];
    for (const c of candidates) {
      if (c && !isMatchupName(c)) return String(c).trim();
    }
    return 'Pick';
  };
  window.lgbLegPickText = lgbLegPickText;

  // Team Logo + Proper Readable Matchup Resolver across NFL, NBA, NHL, MLB & Soccer
  const __LGB_TEAM_NAMES = {
    // NFL
    ARI:'Cardinals',ATL:'Falcons',BAL:'Ravens',BUF:'Bills',CAR:'Panthers',CHI:'Bears',CIN:'Bengals',CLE:'Browns',
    DAL:'Cowboys',DEN:'Broncos',DET:'Lions',GB:'Packers',HOU:'Texans',IND:'Colts',JAC:'Jaguars',JAX:'Jaguars',
    KC:'Chiefs',LV:'Raiders',LAC:'Chargers',LAR:'Rams',LA:'Rams',MIA:'Dolphins',MIN:'Vikings',NE:'Patriots',
    NO:'Saints',NYG:'Giants',NYJ:'Jets',PHI:'Eagles',PIT:'Steelers',SF:'49ers',SEA:'Seahawks',TB:'Buccaneers',
    TEN:'Titans',WAS:'Commanders',WSH:'Commanders',
    // NBA
    BKN:'Nets',BOS:'Celtics',CHA:'Hornets',GS:'Warriors',GSW:'Warriors',LAL:'Lakers',MEM:'Grizzlies',MIL:'Bucks',
    NOP:'Pelicans',NYK:'Knicks',NY:'Knicks',OKC:'Thunder',ORL:'Magic',PHX:'Suns',POR:'Trail Blazers',SAC:'Kings',
    SA:'Spurs',SAS:'Spurs',TOR:'Raptors',UTA:'Jazz',UTAH:'Jazz',
    // NHL
    ANA:'Ducks',BOS_NHL:'Bruins',BUF_NHL:'Sabres',CGY:'Flames',CAR_NHL:'Hurricanes',CHI_NHL:'Blackhawks',COL:'Avalanche',
    CBJ:'Blue Jackets',DAL_NHL:'Stars',DET_NHL:'Red Wings',EDM:'Oilers',FLA:'Panthers',LAK:'Kings',LA_NHL:'Kings',
    MIN_NHL:'Wild',MTL:'Canadiens',NSH:'Predators',NJ:'Devils',NJD:'Devils',NYI:'Islanders',NYR:'Rangers',
    OTT:'Senators',PHI_NHL:'Flyers',PIT_NHL:'Penguins',SJ:'Sharks',SJS:'Sharks',SEA_NHL:'Kraken',STL:'Blues',
    TB_NHL:'Lightning',TBL:'Lightning',TOR_NHL:'Maple Leafs',UTA_NHL:'Utah HC',VAN:'Canucks',VGK:'Golden Knights',
    WSH_NHL:'Capitals',WPG:'Jets',
    // Soccer
    VCF:'Valencia',VAL:'Valencia',GET:'Getafe',RMA:'Real Madrid',ATH:'Athletic Club',BAR:'Barcelona',ATM:'Atlético',
    BET:'Real Betis',RBB:'Real Betis',OSA:'Osasuna',ELC:'Elche',SEV:'Sevilla',EVE:'Everton',FUL:'Fulham',
    NEW:'Newcastle',SUN:'Sunderland',ARS:'Arsenal',TOT:'Tottenham',LIV:'Liverpool',MCI:'Man City',MUN:'Man Utd',
    CHE:'Chelsea',LAZ:'Lazio',ATA:'Atalanta',JUV:'Juventus',UDI:'Udinese',ACM:'AC Milan',MIL_SOC:'AC Milan',
    PAR:'Parma',INT:'Inter',BVB:'Dortmund',DOR:'Dortmund',SCH:'Schalke 04',S04:'Schalke 04',BAY:'Bayern',
    VFB:'Stuttgart',OLM:'Marseille',NIC:'Nice',ASM:'Monaco',ANG:'Angers',EST:'Troyes',TRY:'Troyes',OL:'Lyon',
    LYON:'Lyon',PSG:'PSG',CLT:'Charlotte FC',CIN_SOC:'Cincinnati',NE_SOC:'New England',CLB:'Columbus',
    STL_SOC:'St. Louis',DAL_SOC:'FC Dallas',VAN_SOC:'Vancouver',SJ_SOC:'San Jose',CRA:'Cruz Azul',CAZ:'Cruz Azul',
    TOL:'Toluca',CDG:'Guadalajara',GDL:'Guadalajara',MON:'Monterrey',MTY:'Monterrey',WPH:'Wellington',ADU:'Adelaide',
    "ABE_SOC":"Aberdeen","ABH_SOC":"Abha","ACM_SOC":"AC Milan","ACV_SOC":"Acad\u00e9mico","ADO_SOC":"ADO Den Haag","AEK_SOC":"AEK Athens","AFC_SOC":"Alianza FC","AGD_SOC":"\u00c1guilas Doradas","AGF_SOC":"AGF","AHL_SOC":"Al Ahli","AJA_SOC":"Ajax","ALA_SOC":"Alav\u00e9s","ALF_SOC":"Al Faisaly","ALV_SOC":"Alverca","AME_SOC":"Am\u00e9rica","AMED_SOC":"Amed SFK","AND_SOC":"Anderlecht","ANG_SOC":"Angers","ARA_SOC":"Ararat-Armenia","ARS_SOC":"Arsenal","ASL_SOC":"Atl. San Luis","ASM_SOC":"Monaco","ATA_SOC":"Atalanta","ATH_SOC":"Athletic Club","ATL_SOC":"Atlante","ATM_SOC":"Atl\u00e9tico","ATS_SOC":"Atlas","ATX_SOC":"Austin","AUX_SOC":"Auxerre","AVL_SOC":"Aston Villa","AZ_SOC":"AZ Alkmaar","AZA_SOC":"AZ Alkmaar","B04_SOC":"Leverkusen","BAH_SOC":"Bahia","BAR_SOC":"Barcelona","BAY_SOC":"Bayern Munich","BBL_SOC":"Borac","BEN_SOC":"Benfica","BES_SOC":"Besiktas","BET_SOC":"Real Betis","BHA_SOC":"Brighton","BIR_SOC":"Birmingham","BLK_SOC":"Blackburn","BMG_SOC":"Gladbach","BMU_SOC":"Bayern Munich","BODO_SOC":"Bodo/Glimt","BOG_SOC":"Bologna","BOL_SOC":"Bologna","BOT_SOC":"Botafogo","BOU_SOC":"Bournemouth","BRA_SOC":"Bragantino","BRC_SOC":"Bristol City","BRE_SOC":"Brentford","BRU_SOC":"Club Brugge","BUC_SOC":"Bucaramanga","BUR_SOC":"Burnley","BVB_SOC":"Dortmund","CAG_SOC":"Cagliari","CAL_SOC":"Once Caldas","CAM_SOC":"Cambuur","CAP_SOC":"Athletico-PR","CAR_SOC":"Cardiff","CAY_SOC":"Caykur Rizespor","CAZ_SOC":"Cruz Azul","CDN_SOC":"Nacional","CDSC_SOC":"Santa Clara","CEL_SOC":"Celtic","CFC_SOC":"Coritiba","CHA_SOC":"Charlton","CHE_SOC":"Chelsea","CHI_SOC":"Chicago","CIN_SOC":"Cincinnati","CLB_SOC":"Columbus","CLT_SOC":"Charlotte","COL_SOC":"Colorado","COM_SOC":"Como","COMO_SOC":"Como","COR_SOC":"\u00c7orum FK","COV_SOC":"Coventry","CPAC_SOC":"Casa Pia","CRA_SOC":"Craiova","CRU_SOC":"Cruzeiro","CRY_SOC":"Crystal Palace","CSKA_SOC":"CSKA Sofia","CUC_SOC":"C\u00facuta","DAL_SOC":"Dallas","DC_SOC":"D.C. United","DCI_SOC":"Cali","DEP_SOC":"Deportivo","DER_SOC":"Derby","DIM_SOC":"Ind. Medell\u00edn","DIR_SOC":"Al Diriyah","DOR_SOC":"Dortmund","DUN_SOC":"Dundee","DUU_SOC":"Dundee Utd","DZG_SOC":"Dinamo Zagreb","EGN_SOC":"Egnatia","ELC_SOC":"Elche","ELV_SOC":"Elversberg","EPF_SOC":"Estoril","ERZ_SOC":"Erzurum","ESP_SOC":"Espanyol","EST_SOC":"Estrela","ETT_SOC":"Al Ettifaq","EVE_SOC":"Everton","EXC_SOC":"Excelsior","EYU_SOC":"Eyupspor","FALK_SOC":"Falkirk","FAT_SOC":"Al Fateh","FAY_SOC":"Al Fayha","FCA_SOC":"Augsburg","FCF_SOC":"FC Famalicao","FCN_SOC":"Nordsj\u00e6lland","FCP_SOC":"FC Porto","FCU_SOC":"Union Berlin","FEN_SOC":"Fenerbahce","FER_SOC":"Ferencvaros","FEY_SOC":"Feyenoord","FIO_SOC":"Fiorentina","FLA_SOC":"Flamengo","FLU_SOC":"Fluminense","FOR_SOC":"Fortuna","FRO_SOC":"Frosinone","FTC_SOC":"Ferencvaros","FUL_SOC":"Fulham","GAE_SOC":"Go Ahead Eagles","GAL_SOC":"Galatasaray","GAZ_SOC":"Gaziantep","GDL_SOC":"Guadalajara","GEN_SOC":"Genk","GENT_SOC":"KAA Gent","GET_SOC":"Getafe","GOZ_SOC":"Goztepe","GRE_SOC":"Gr\u00eamio","GRO_SOC":"FC Groningen","GVFC_SOC":"Gil Vicente","HAC_SOC":"Le Havre AC","HAJ_SOC":"Hajduk Split","HAZ_SOC":"Al Hazem","HBE_SOC":"Hapoel Be'er","HEE_SOC":"Heerenveen","HIB_SOC":"Hibernian","HIBS_SOC":"Hibernian","HIL_SOC":"Al Hilal","HOM_SOC":"Hearts","HOU_SOC":"Houston","HSV_SOC":"Hamburg","HUL_SOC":"Hull","IBE_SOC":"Iberia 1999","IBFK_SOC":"Istanbul BB","IDE_SOC":"Inter D'Escaldes","INT_SOC":"Inter","IPS_SOC":"Ipswich","ITT_SOC":"Al Ittihad","JABL_SOC":"Jablonec","JAG_SOC":"Jagiellonia","JUA_SOC":"Ju\u00e1rez","JUN_SOC":"Atl. Junior","JUV_SOC":"Juventus","KAA_SOC":"KAA Gent","KAI_SOC":"Kairat Almaty","KAS_SOC":"Kasimpasa","KBH_SOC":"K\u00f8benhavn","KHA_SOC":"Al Khaleej","KHO_SOC":"Al Kholood","KIL_SOC":"Kilmarnock","KNY_SOC":"Konyaspor","KOC_SOC":"Kocaelispor","KOE_SOC":"FC Koln","KUPS_SOC":"KuPS Kuopio","LA_SOC":"LA Galaxy","LAFC_SOC":"LAFC","LAS_SOC":"LASK Linz","LAZ_SOC":"Lazio","LCN_SOC":"Lincoln City","LEC_SOC":"Lecce","LECH_SOC":"Lech Poznan","LEE_SOC":"Leeds","LEO_SOC":"Le\u00f3n","LEV_SOC":"Leverkusen","LFC_SOC":"Liverpool","LIL_SOC":"Lille","LILL_SOC":"Lille","LIV_SOC":"Liverpool","LLA_SOC":"Llaneros FC","LOR_SOC":"Lorient","LPO_SOC":"Lech Poznan","LRI_SOC":"Red Imps","LSK_SOC":"Lillestrom","LUG_SOC":"FC Lugano","LYON_SOC":"Lyon","M05_SOC":"Mainz","MAN_SOC":"Man Utd","MAR_SOC":"Maritimo","MCF_SOC":"M\u00e1laga","MCI_SOC":"Man City","MFC_SOC":"Moreirense","MIA_SOC":"Miami","MID_SOC":"Midtjylland","MIL_SOC":"AC Milan","MIN_SOC":"Minnesota","MIR_SOC":"Mirassol","MJA_SOC":"Mj\u00e4llby","MNC_SOC":"Man City","MNS_SOC":"Le Mans","MON_SOC":"Monza","MOT_SOC":"Motherwell","MTL_SOC":"CF Montr\u00e9al","MTY_SOC":"Monterrey","MUN_SOC":"Man Utd","NAL_SOC":"Atl. Nacional","NAP_SOC":"Napoli","NCX_SOC":"Necaxa","NE_SOC":"New England","NEC_SOC":"NEC","NEOM_SOC":"Neom SC","NEW_SOC":"Newcastle","NFO_SOC":"Nottm Forest","NIC_SOC":"Nice","NICE_SOC":"Nice","NIJ_SOC":"NEC","NKC_SOC":"NK Celje","NOR_SOC":"Norwich City","NSH_SOC":"Nashville","NSR_SOC":"Al Nassr","NYC_SOC":"NYCFC","OFI_SOC":"OFI Crete","OL_SOC":"Lyon","OLM_SOC":"Marseille","OLY_SOC":"Olympiacos","OMO_SOC":"Omonia","OMON_SOC":"Omonia","ORL_SOC":"Orlando","OSA_SOC":"Osasuna","PAC_SOC":"Pachuca","PAF_SOC":"Pafos","PAL_SOC":"Palmeiras","PAO_SOC":"Panathinaikos","PAR_SOC":"Parma","PAS_SOC":"Pasto","PEC_SOC":"PEC Zwolle","PER_SOC":"Pereira","PHI_SOC":"Philadelphia","PLZ_SOC":"Plzen","PNE_SOC":"Preston","POR_SOC":"Portland","PSG_SOC":"PSG","PSV_SOC":"PSV","PUE_SOC":"Puebla","QAD_SOC":"Al Qadsiah","QPR_SOC":"QPR","QRO_SOC":"Queretaro","RAC_SOC":"Racing","RAFC_SOC":"Rio Ave","RAN_SOC":"Rangers","RAY_SOC":"Rayo Vallecano","RBB_SOC":"Real Betis","RBL_SOC":"RB Leipzig","RBNY_SOC":"Red Bull NY","RBS_SOC":"Salzburg","RCL_SOC":"Lens","RCS_SOC":"Strasbourg","REMO_SOC":"Remo","REN_SOC":"Rennes","RFC_SOC":"Rangers","RIG_SOC":"Riga FC","RIY_SOC":"Al Riyadh","RMA_SOC":"Real Madrid","ROM_SOC":"Roma","ROMA_SOC":"Roma","RSB_SOC":"Red Star","RSC_SOC":"Anderlecht","RSL_SOC":"Salt Lake","RSO_SOC":"Real Sociedad","RVC_SOC":"Rayo Vallecano","S04_SOC":"Schalke 04","SAB_SOC":"Sabah","SAM_SOC":"Samsunspor","SAN_SOC":"Santos","SAO_SOC":"S\u00e3o Paulo","SAS_SOC":"Sassuolo","SBH_SOC":"S Bratislava","SCB_SOC":"Braga","SCF_SOC":"Freiburg","SCH_SOC":"Schalke 04","SCP_SOC":"Sporting CP","SD_SOC":"San Diego","SEA_SOC":"Seattle","SEV_SOC":"Sevilla","SFE_SOC":"Santa Fe","SGE_SOC":"Eintracht","SHA_SOC":"Al Shabab","SHK_SOC":"Shakhtar","SHU_SOC":"Sheffield Utd","SJ_SOC":"San Jose","SKB_SOC":"Braga","SKBR_SOC":"SK Brann","SKC_SOC":"Kansas City","SLA_SOC":"Slavia Prague","SLB_SOC":"Benfica","SLO_SOC":"S Bratislava","SLP_SOC":"Slavia Prague","SLZ_SOC":"RB Salzburg","SOU_SOC":"Southampton","SPA_SOC":"Sparta","SPO_SOC":"Sporting CP","SPP_SOC":"Sparta","STB_SOC":"Rennes","STG_SOC":"Sturm Graz","STJ_SOC":"St Johnstone","STK_SOC":"Stoke","STL_SOC":"St. Louis","STM_SOC":"St Mirren","STR_SOC":"Strasbourg","STT_SOC":"Ajax","STU_SOC":"Sturm Graz","STVV_SOC":"Sint-Truidense","SUN_SOC":"Sunderland","SVW_SOC":"Werder Bremen","SWA_SOC":"Swansea","TAA_SOC":"Al Taawoun","TBD AWAY_SOC":"TBD Away","TBD HOME_SOC":"TBD Home","TEL_SOC":"Telstar","TFC_SOC":"Toulouse","THUN_SOC":"FC Thun","TIJ_SOC":"Tijuana","TOL_SOC":"Toluca","TOR_SOC":"Torino","TOT_SOC":"Tottenham","TOU_SOC":"Toulouse","TRA_SOC":"Trabzonspor","TRAB_SOC":"Trabzonspor","TRY_SOC":"Troyes","TSG_SOC":"Hoffenheim","TWE_SOC":"FC Twente","UANL_SOC":"Tigres","UDI_SOC":"Udinese","UNAM_SOC":"UNAM","UNI_SOC":"Union Berlin","USG_SOC":"Union SG","UTR_SOC":"FC Utrecht","VAL_SOC":"Valencia","VAN_SOC":"Vancouver","VAS_SOC":"Vasco","VCF_SOC":"Valencia","VEN_SOC":"Venezia","VFB_SOC":"Stuttgart","VFK_SOC":"Viking FK","VIK_SOC":"Viking FK","VIL_SOC":"Villarreal","VIT_SOC":"Vit\u00f3ria","VSC_SOC":"Vit\u00f3ria","WAT_SOC":"Watford","WBA_SOC":"West Brom","WHU_SOC":"West Ham","WIL_SOC":"Willem II","WOL_SOC":"Wolves","WXM_SOC":"Wrexham","ZAL_SOC":"Kauno Zalgiris","ZWO_SOC":"PEC Zwolle"
  };
  const __LGB_SOCCER_IDS = {
    "1. FC UNION BERLIN":598,"ABE":263,"ABERDEEN":263,"ABH":21833,"ABHA":21833,"AC MILAN":103,"ACAD\u00c9MICO":21607,"ACAD\u00c9MICO DE VISEU":21607,"ACM":103,"ACV":21607,"ADO":2726,"ADO DEN HAAG":2726,"AEK":887,"AEK ATHENS":887,"AFC":9761,"AFC BOURNEMOUTH":349,"AGD":9762,"AGF":7853,"AHL":8346,"AJ AUXERRE":172,"AJA":139,"AJAX":139,"AJAX AMSTERDAM":139,"AL AHLI":8346,"AL DIRIYAH":131746,"AL ETTIFAQ":8363,"AL FAISALY":21446,"AL FATEH":13033,"AL FAYHA":21827,"AL HAZEM":21964,"AL HILAL":929,"AL ITTIHAD":2276,"AL KHALEEJ":21829,"AL KHOLOOD":22028,"AL NASSR":817,"AL QADSIAH":22022,"AL RIYADH":21965,"AL SHABAB":793,"AL TAAWOUN":18459,"ALA":96,"ALANYASPOR":9078,"ALAV\u00c9S":96,"ALF":21446,"ALIANZA FC":9761,"ALV":21613,"ALVERCA":21613,"AME":227,"AMED":132335,"AMED SFK":132335,"AM\u00c9RICA":227,"AM\u00c9RICA CALI":8109,"AM\u00c9RICA DE CALI":8109,"AND":441,"ANDERLECHT":441,"ANG":7868,"ANGERS":7868,"ARA":20024,"ARARAT-ARMENIA":20024,"AROUCA":15784,"ARS":359,"ARSENAL":359,"AS MONACO":174,"AS ROMA":104,"ASL":15720,"ASM":174,"ASTON VILLA":362,"ATA":105,"ATALANTA":105,"ATH":93,"ATHLETIC":93,"ATHLETIC CLUB":93,"ATHLETICO-PR":3458,"ATL":226,"ATL. JUNIOR":4815,"ATL. NACIONAL":5264,"ATL. SAN LUIS":15720,"ATLANTA":18418,"ATLANTA UNITED FC":18418,"ATLANTE":226,"ATLAS":216,"ATL\u00c9TICO":1068,"ATL\u00c9TICO BUCARAMANGA":6137,"ATL\u00c9TICO DE SAN LUIS":15720,"ATL\u00c9TICO JUNIOR":4815,"ATL\u00c9TICO MADRID":1068,"ATL\u00c9TICO NACIONAL":5264,"ATL\u00c9TICO-MG":7632,"ATM":1068,"ATS":216,"ATX":20906,"AUGSBURG":3841,"AUSTIN":20906,"AUSTIN FC":20906,"AUX":172,"AUXERRE":172,"AVL":362,"AZ":140,"AZ ALKMAAR":140,"AZA":140,"B04":131,"BAH":9967,"BAHIA":9967,"BAR":83,"BARCELONA":83,"BAY":132,"BAYER LEVERKUSEN":131,"BAYERN":132,"BAYERN MUNICH":132,"BBL":20710,"BEN":1929,"BENFICA":1929,"BES":1895,"BESIKTAS":1895,"BET":244,"BETIS":244,"BHA":331,"BIR":392,"BIRMINGHAM":392,"BIRMINGHAM CITY":392,"BLACKBURN":365,"BLACKBURN ROVERS":365,"BLK":365,"BMG":268,"BMU":132,"BODO":2980,"BODO/GLIMT":2980,"BOG":107,"BOL":107,"BOLOGNA":107,"BOLTON":358,"BOLTON WANDERERS":358,"BORAC":20710,"BORAC BANJA LUKA":20710,"BORO":369,"BORUSSIA DORTMUND":124,"BORUSSIA M\u00d6NCHENGLADBACH":268,"BOT":6086,"BOTAFOGO":6086,"BOU":349,"BOURNEMOUTH":349,"BOYAC\u00c1 CHIC\u00d3 FC":5480,"BRA":6079,"BRAGA":2994,"BRAGANTINO":6079,"BRC":333,"BRE":337,"BREMEN":137,"BRENTFORD":337,"BREST":6997,"BRIGHTON":331,"BRIGHTON & HOVE ALBION":331,"BRISTOL CITY":333,"BRU":570,"BUC":6137,"BUCARAMANGA":6137,"BUR":379,"BURNLEY":379,"BVB":124,"C PALACE":384,"C.D. NACIONAL":3472,"CAG":2925,"CAGLIARI":2925,"CAL":2919,"CALI":2672,"CAM":3736,"CAMBUUR":3736,"CAP":3458,"CAR":347,"CARDIFF":347,"CARDIFF CITY":347,"CASA PIA":21581,"CAY":7656,"CAYKUR RIZESPOR":7656,"CAZ":218,"CDN":3472,"CDSC":12215,"CEL":256,"CELTA VIGO":85,"CELTIC":256,"CF MONTR\u00c9AL":9720,"CFC":3456,"CHA":372,"CHAPECOENSE":9318,"CHARLOTTE":21300,"CHARLOTTE FC":21300,"CHARLTON":372,"CHARLTON ATHLETIC":372,"CHE":363,"CHELSEA":363,"CHI":182,"CHICAGO":182,"CHICAGO FIRE FC":182,"CHIC\u00d3 FC":5480,"CIN":18267,"CINCINNATI":18267,"CLB":183,"CLT":21300,"CLUB BRUGGE":570,"COL":184,"COLOGNE":122,"COLORADO":184,"COLORADO RAPIDS":184,"COLUMBUS":183,"COLUMBUS CREW":183,"COM":2572,"COMO":2572,"COR":132334,"CORINTHIANS":874,"CORITIBA":3456,"COV":388,"COVENTRY":388,"COVENTRY CITY":388,"CPAC":21581,"CRA":8089,"CRAIOVA":8089,"CRU":2022,"CRUZ AZUL":218,"CRUZEIRO":2022,"CRY":384,"CRYSTAL PALACE":384,"CSKA":10834,"CSKA SOFIA":10834,"CUC":6101,"C\u00daCUTA":6101,"C\u00daCUTA DEPORTIVO":6101,"D.C. UNITED":193,"DAL":185,"DALLAS":185,"DC":193,"DCI":2672,"DEP":90,"DEPORTES TOLIMA":5489,"DEPORTIVO":90,"DEPORTIVO CALI":2672,"DEPORTIVO PASTO":5485,"DEPORTIVO PEREIRA":5486,"DER":374,"DERBY":374,"DERBY COUNTY":374,"DIM":2690,"DINAMO ZAGREB":597,"DIR":131746,"DOR":124,"DORTMUND":124,"DUN":261,"DUNDEE":261,"DUNDEE UNITED":264,"DUNDEE UTD":254,"DUU":254,"DZG":597,"EGN":21943,"EGNATIA":21943,"EINTRACHT":125,"EINTRACHT FRANKFURT":125,"ELC":3751,"ELCHE":3751,"ELV":10388,"ELVERSBERG":10388,"EPF":12216,"ERZ":19267,"ERZURUM":19267,"ERZURUM BB":19267,"ESP":88,"ESPANYOL":88,"EST":21610,"ESTORIL":12216,"ESTRELA":21610,"ETT":8363,"EVE":368,"EVERTON":368,"EXC":2566,"EXCELSIOR":2566,"EYU":20729,"EYUPSPOR":20729,"F.C. K\u00d8BENHAVN":909,"FALK":254,"FALKIRK":254,"FAT":13033,"FAY":21827,"FC AUGSBURG":3841,"FC CINCINNATI":18267,"FC COLOGNE":122,"FC DALLAS":185,"FC FAMALICAO":12698,"FC GRONINGEN":145,"FC JU\u00c1REZ":17851,"FC KOLN":122,"FC LUGANO":7672,"FC MIDTJYLLAND":572,"FC NORDSJ\u00c6LLAND":3101,"FC PORTO":437,"FC THUN":3024,"FC TWENTE":152,"FC UTRECHT":153,"FCA":3841,"FCF":12698,"FCN":3101,"FCP":437,"FCU":598,"FEN":436,"FENERBAHCE":436,"FER":622,"FERENCVAROS":622,"FEY":142,"FEYENOORD":142,"FEYENOORD ROTTERDAM":142,"FIO":109,"FIORENTINA":109,"FLA":819,"FLAMENGO":819,"FLU":3445,"FLUMINENSE":3445,"FOR":143,"FORTALEZA":4928,"FORTALEZA CEIF":4928,"FORTUNA":143,"FORTUNA SITTARD":143,"FRANKFURT":125,"FREIBURG":126,"FRO":4057,"FROSINONE":4057,"FTC":622,"FUL":370,"FULHAM":370,"GAE":3706,"GAL":432,"GALATASARAY":432,"GAZ":20070,"GAZIANTEP":20070,"GAZIANTEP FK":20070,"GDL":219,"GEN":1796,"GENCLERBIRLI":996,"GENCLERBIRLIGI":996,"GENK":1796,"GENOA":3263,"GENT":3611,"GET":2922,"GETAFE":2922,"GIL VICENTE":3699,"GLADBACH":268,"GO AHEAD EAGLES":3706,"GOZ":789,"GOZTEPE":789,"GRE":6273,"GRO":145,"GR\u00caMIO":6273,"GUADALAJARA":219,"GVFC":3699,"HAC":3236,"HAJ":489,"HAJDUK SPLIT":489,"HAMBURG":127,"HAMBURG SV":127,"HAPOEL BE'ER":13083,"HAZ":21964,"HBE":13083,"HEART OF MIDLOTHIAN":262,"HEARTS":262,"HEE":146,"HEERENVEEN":146,"HIB":258,"HIBERNIAN":258,"HIBS":258,"HIL":929,"HOFFENHEIM":7911,"HOM":262,"HOU":6077,"HOUSTON":6077,"HOUSTON DYNAMO FC":6077,"HSV":127,"HUL":306,"HULL":306,"HULL CITY":306,"IBE":20025,"IBERIA 1999":20025,"IBFK":7914,"IDE":20703,"IND. MEDELL\u00cdN":2690,"INDEPENDIENTE MEDELL\u00cdN":2690,"INDEPENDIENTE SANTA FE":5488,"INT":110,"INTER":110,"INTER BOGOT\u00c1":7445,"INTER D'ESCALDES":20703,"INTER MIAMI CF":20232,"INTER MILAN":110,"INTERNACIONAL":1936,"INTERNACIONAL DE BOGOT\u00c1":7445,"INTERNAZIONALE":110,"IPS":373,"IPSWICH":373,"IPSWICH TOWN":373,"ISTANBUL BASAKSEHIR":7914,"ISTANBUL BB":7914,"ITT":2276,"JABL":7922,"JABLONEC":7922,"JAG":11505,"JAGIELLONIA":11505,"JAGIELLONIA BIALYSTOK":11505,"JAGUARES":10309,"JAGUARES DE C\u00d3RDOBA":10309,"JUA":17851,"JUN":4815,"JUV":111,"JUVENTUS":111,"JU\u00c1REZ":17851,"KAA":3611,"KAA GENT":3611,"KAI":2528,"KAIRAT ALMATY":2528,"KANSAS CITY":186,"KAS":6870,"KASIMPASA":6870,"KAUNO ZALGIRIS":20028,"KBH":909,"KHA":21829,"KHO":22028,"KIL":260,"KILMARNOCK":260,"KNY":7648,"KOC":995,"KOCAELISPOR":995,"KOE":122,"KONYASPOR":7648,"KUPS":8169,"KUPS KUOPIO":8169,"K\u00d8BENHAVN":909,"LA":187,"LA GALAXY":187,"LAFC":18966,"LAS":4411,"LASK LINZ":4411,"LAZ":112,"LAZIO":112,"LCN":314,"LE HAVRE AC":3236,"LE MANS":2697,"LEC":113,"LECCE":113,"LECH":2990,"LECH POZNAN":2990,"LEE":357,"LEEDS":357,"LEEDS UNITED":357,"LENS":175,"LEO":228,"LEV":131,"LEVANTE":1538,"LEVERKUSEN":131,"LEVSKI SOFIA":490,"LE\u00d3N":228,"LFC":364,"LIL":166,"LILL":166,"LILLE":166,"LILLESTROM":987,"LINCOLN CITY":314,"LINCOLN RED IMPS":17856,"LIV":364,"LIVERPOOL":364,"LLA":7915,"LLANEROS FC":7915,"LOR":273,"LORIENT":273,"LPO":2990,"LRI":17856,"LSK":987,"LUG":7672,"LYON":167,"M05":2950,"MAINZ":2950,"MAN":360,"MAN CITY":382,"MAN UTD":360,"MANCHESTER CITY":382,"MANCHESTER UNITED":360,"MAR":552,"MARITIMO":552,"MARSEILLE":176,"MCF":99,"MCI":382,"MFC":3696,"MIA":20232,"MIAMI":20232,"MID":572,"MIDDLESBROUGH":369,"MIDTJYLLAND":572,"MIL":103,"MILAN":103,"MILLONARIOS":5484,"MILLWALL":391,"MIN":17362,"MINNESOTA":17362,"MINNESOTA UNITED FC":17362,"MIR":9169,"MIRASSOL":9169,"MJA":20301,"MJ\u00c4LLBY":20301,"MJ\u00c4LLBY AIF":20301,"MNC":382,"MNS":2697,"MON":4007,"MONACO":174,"MONTERREY":220,"MONZA":4007,"MOREIRENSE":3696,"MOT":266,"MOTHERWELL":266,"MTL":9720,"MTY":220,"MUN":360,"M\u00c1LAGA":99,"NACIONAL":3472,"NAL":5264,"NAP":114,"NAPOLI":114,"NASHVILLE":18986,"NASHVILLE SC":18986,"NCX":229,"NE":189,"NEC":147,"NEC NIJMEGEN":147,"NECAXA":229,"NEOM":130899,"NEOM SC":130899,"NEW":361,"NEW ENGLAND":189,"NEW ENGLAND REVOLUTION":189,"NEW YORK CITY FC":17606,"NEWCASTLE":361,"NEWCASTLE UNITED":361,"NFO":393,"NIC":2502,"NICE":2502,"NIJ":147,"NK CELJE":3362,"NKC":3362,"NOR":381,"NORDSJ\u00c6LLAND":3101,"NORWICH CITY":381,"NOTTINGHAM FOREST":393,"NOTTM FOREST":393,"NSH":18986,"NSR":817,"NYC":17606,"NYCFC":17606,"OFI":1010,"OFI CRETE":1010,"OL":167,"OLM":176,"OLY":435,"OLYMPIACOS":435,"OMO":617,"OMON":617,"OMONIA":617,"OMONIA NICOSIA":617,"ONCE CALDAS":2919,"ORL":12011,"ORLANDO":12011,"ORLANDO CITY SC":12011,"OSA":97,"OSASUNA":97,"PAC":234,"PACHUCA":234,"PADERBORN":3307,"PAF":22281,"PAFOS":22281,"PAL":2029,"PALMEIRAS":2029,"PANATHINAIKOS":443,"PAO":443,"PAR":115,"PARIS FC":6851,"PARIS SAINT-GERMAIN":160,"PARMA":115,"PAS":5485,"PASTO":5485,"PEC":2565,"PEC ZWOLLE":2565,"PER":5486,"PEREIRA":5486,"PHI":10739,"PHILADELPHIA":10739,"PHILADELPHIA UNION":10739,"PLZ":11706,"PLZEN":11706,"PNE":394,"POR":9723,"PORTLAND":9723,"PORTLAND TIMBERS":9723,"PORTSMOUTH":385,"PRESTON":394,"PRESTON NORTH END":394,"PSG":160,"PSV":148,"PSV EINDHOVEN":148,"PUE":231,"PUEBLA":231,"PUMAS UNAM":233,"QAD":22022,"QPR":334,"QRO":222,"QUEENS PARK RANGERS":334,"QUERETARO":222,"QUER\u00c9TARO":222,"RAC":87,"RACING":87,"RACING SANTANDER":87,"RAFC":3822,"RAN":257,"RANGERS":257,"RAY":101,"RAYO":101,"RAYO VALLECANO":101,"RB LEIPZIG":11420,"RB SALZBURG":2790,"RBB":244,"RBL":11420,"RBNY":190,"RBS":2790,"RCL":175,"RCS":180,"REAL BETIS":244,"REAL MADRID":86,"REAL SALT LAKE":4771,"REAL SOCIEDAD":89,"RED BULL BRAGANTINO":6079,"RED BULL NEW YORK":190,"RED BULL NY":190,"RED IMPS":17856,"RED STAR":2290,"RED STAR BELGRADE":2290,"REMO":4936,"REN":169,"RENNES":169,"RFC":257,"RIG":19246,"RIGA FC":19246,"RIO AVE":3822,"RIY":21965,"RMA":86,"ROM":104,"ROMA":104,"RSB":2290,"RSC":441,"RSL":4771,"RSO":89,"RVC":101,"S BRATISLAVA":521,"S04":133,"SAB":21922,"SABAH":21922,"SABAH FK":21922,"SALT LAKE":4771,"SALZBURG":2790,"SAM":11429,"SAMSUNSPOR":11429,"SAN":225,"SAN DIEGO":22529,"SAN DIEGO FC":22529,"SAN JOSE":191,"SAN JOSE EARTHQUAKES":191,"SANTA CLARA":12215,"SANTA FE":5488,"SANTOS":225,"SAO":2026,"SAS":3997,"SASSUOLO":3997,"SBH":521,"SC CAMBUUR":3736,"SC FREIBURG":126,"SC PADERBORN 07":3307,"SCB":2994,"SCF":126,"SCH":133,"SCHALKE":133,"SCHALKE 04":133,"SCP":2250,"SD":22529,"SEA":9726,"SEATTLE":9726,"SEATTLE SOUNDERS FC":9726,"SEV":243,"SEVILLA":243,"SFE":5488,"SGE":125,"SHA":793,"SHAKHTAR":493,"SHAKHTAR DONETSK":493,"SHEFFIELD UNITED":398,"SHEFFIELD UTD":398,"SHK":493,"SHU":398,"SINT-TRUIDENSE":936,"SJ":191,"SK BRANN":620,"SK STURM GRAZ":3746,"SKB":2994,"SKBR":620,"SKC":186,"SLA":494,"SLAVIA PRAGUE":494,"SLB":1929,"SLO":521,"SLOVAN BRATISLAVA":521,"SLP":494,"SLZ":2790,"SOU":376,"SOUTHAMPTON":376,"SPA":151,"SPARTA":151,"SPARTA PRAGUE":433,"SPARTA ROTTERDAM":151,"SPO":2250,"SPORTING":2250,"SPORTING CP":2250,"SPORTING KANSAS CITY":186,"SPP":433,"SPURS":367,"ST JOHNSTONE":267,"ST MIRREN":250,"ST. LOUIS":21812,"ST. LOUIS CITY SC":21812,"STADE RENNAIS":169,"STB":169,"STG":3746,"STJ":267,"STK":336,"STL":21812,"STM":250,"STOKE":336,"STOKE CITY":336,"STR":180,"STRASBOURG":180,"STT":139,"STU":3746,"STURM GRAZ":3746,"STUTTGART":134,"STVV":936,"SUN":366,"SUNDERLAND":366,"SV ELVERSBERG":10388,"SVW":137,"SWA":318,"SWANSEA":318,"SWANSEA CITY":318,"S\u00c3O PAULO":2026,"TAA":18459,"TBD AWAY":131554,"TBD HOME":131556,"TEL":3735,"TELSTAR":3735,"TFC":179,"THUN":3024,"TIGRES":232,"TIGRES UANL":232,"TIJ":10125,"TIJUANA":10125,"TOL":223,"TOLIMA":5489,"TOLUCA":223,"TOR":239,"TORINO":239,"TORONTO":7318,"TORONTO FC":7318,"TORREENSE":21615,"TOT":367,"TOTTENHAM":367,"TOTTENHAM HOTSPUR":367,"TOU":179,"TOULOUSE":179,"TRA":997,"TRAB":997,"TRABZONSPOR":997,"TROYES":170,"TRY":170,"TSG":7911,"TSG HOFFENHEIM":7911,"TWE":152,"UANL":232,"UDI":118,"UDINESE":118,"UNAM":233,"UNI":598,"UNION BERLIN":598,"UNION SG":5807,"UNION ST.-GILLOISE":5807,"UNIVERSITATEA CRAIOVA":8089,"USG":5807,"UTR":153,"VAL":94,"VALENCIA":94,"VAN":9727,"VANCOUVER":9727,"VANCOUVER WHITECAPS":9727,"VAS":3454,"VASCO":3454,"VASCO DA GAMA":3454,"VCF":94,"VEN":17530,"VENEZIA":17530,"VFB":134,"VFB STUTTGART":134,"VFK":510,"VIK":510,"VIKING FK":510,"VIKTORIA PLZEN":11706,"VIL":102,"VILLARREAL":102,"VIT":3457,"VIT\u00d3RIA":5309,"VIT\u00d3RIA DE GUIMARAES":5309,"VSC":5309,"WAT":395,"WATFORD":395,"WBA":383,"WERDER BREMEN":137,"WEST BROM":383,"WEST BROMWICH ALBION":383,"WEST HAM":371,"WEST HAM UNITED":371,"WHU":371,"WIL":156,"WILLEM II":156,"WOL":380,"WOLVERHAMPTON WANDERERS":380,"WOLVES":380,"WREXHAM":352,"WXM":352,"ZAL":20028,"ZWO":2565,"\u00c1GUILAS DORADAS":9762,"\u00c7ORUM FK":132334
  };
  const lgbTeamLogoUrl = (code, fullName, sportUpper, isSoc) => {
    const c = String(code || '').toUpperCase().trim();
    const n = String(fullName || '').toUpperCase().trim();
    if (isSoc) {
      const id = __LGB_SOCCER_IDS[c] || __LGB_SOCCER_IDS[n] || Object.entries(__LGB_SOCCER_IDS).find(([k]) => k.length >= 4 && n.includes(k))?.[1];
      return id ? `https://a.espncdn.com/i/teamlogos/soccer/500/${id}.png` : '';
    }
    let lg = 'nfl';
    if (sportUpper.includes('NBA')) lg = 'nba';
    else if (sportUpper.includes('NHL')) lg = 'nhl';
    else if (sportUpper.includes('MLB')) lg = 'mlb';
    else if (sportUpper.includes('NFL')) lg = 'nfl';
    else return '';
    const espnMap = {
      nfl: { JAC:'jax', WAS:'wsh', LA:'lar', TB:'tb', NO:'no', NE:'ne', GB:'gb', SF:'sf', KC:'kc', LV:'lv' },
      nba: { UTA:'utah', UTAH:'utah', GS:'gs', GSW:'gs', NO:'no', NOP:'no', NY:'ny', NYK:'ny', SA:'sa', SAS:'sa', PHX:'phx', BKN:'bkn' },
      nhl: { LA:'la', LAK:'la', UTA:'utah', TB:'tb', TBL:'tb', SJ:'sj', SJS:'sj', NJ:'nj', NJD:'nj', WSH:'wsh', WAS:'wsh', VGK:'vgk' },
      mlb: { TB:'tb', KC:'kc', SD:'sd', SF:'sf', CWS:'chw', CHW:'chw', WSH:'wsh', WAS:'wsh' }
    };
    const mapped = (espnMap[lg] && espnMap[lg][c]) || c.toLowerCase();
    return mapped ? `https://a.espncdn.com/i/teamlogos/${lg}/500/${mapped}.png` : '';
  };
  const lgbResolveMatchupMeta = (l) => {
    const tkStr = String(l.ticker || l.event_ticker || '').toUpperCase();
    const sp = String(l.sport || 'SPORTS').toUpperCase();
    const isSoc = /(?:EPL|LALIGA|SERIEA|BUNDESLIGA|LIGUE1|EREDIVISIE|UCL|UEL|UECL|MLS|LIGAMX|BRASILEIRO|ALEAGUE|SCOTTISHPREM|LIGAPORTUGAL|SUPERLIG|SAUDIPL|EFLCHAMPIONSHIP|DIMAYOR|COPADELREY|KNVB|DFBPOKAL|COPPAITALIA|EFLCUP|FACUP|CARABAO|EFLTROPHY|CONCACAF|CONMEBOL|AFCCL)/i.test(tkStr) || /(?:EPL|LALIGA|SERIEA|BUNDESLIGA|LIGUE1|EREDIVISIE|UCL|UEL|UECL|MLS|LIGAMX|SCOTTISHPREM|LIGAPORTUGAL|SUPERLIG|SAUDIPL|EFLCHAMPIONSHIP|DIMAYOR|SOCCER|EFLCUP|FACUP|CARABAO|EFLTROPHY|CONCACAF|CONMEBOL|AFCCL)/i.test(sp);
    const mCode = tkStr.match(/-2\d[A-Z]{3}\d{2}([A-Z]{4,10})/);
    let awayCode = '', homeCode = '';
    const twoChar = ['LV','KC','GB','TB','NO','NE','SF','LA','NY','SJ','NJ','GS','SA','OL'];
    if (mCode) {
      const c = mCode[1];
      let p1 = '', p2 = '';
      if (c.length === 6) { p1 = c.slice(0,3); p2 = c.slice(3); }
      else if (c.length === 5) {
        if (twoChar.includes(c.slice(0,2))) { p1 = c.slice(0,2); p2 = c.slice(2); }
        else { p1 = c.slice(0,3); p2 = c.slice(3); }
      } else if (c.length === 4) { p1 = c.slice(0,2); p2 = c.slice(2); }
      awayCode = isSoc ? p2 : p1;
      homeCode = isSoc ? p1 : p2;
    }
    const rawM = String(l.matchup || l.title || '').replace(/\s*\([^)]*\)/g, '').trim();
    let awayFull = '', homeFull = '';
    const mSplit = rawM.split(/\s+(?:@|vs\.?|at)\s+/i);
    if (mSplit.length === 2 && !/^(full game|over|under)/i.test(mSplit[0])) {
      awayFull = mSplit[0].trim();
      homeFull = mSplit[1].trim();
    }
    const shortName = (code, full) => {
      const sufKey = sp.includes('NHL') ? `${code}_NHL` : (isSoc ? `${code}_SOC` : code);
      if (__LGB_TEAM_NAMES[sufKey]) return __LGB_TEAM_NAMES[sufKey];
      if (__LGB_TEAM_NAMES[code]) return __LGB_TEAM_NAMES[code];
      if (full) {
        // Turn "Jacksonville Jaguars" -> "Jaguars", keep soccer club names intact
        if (isSoc) return full.replace(/\s+FC$/i, '').trim();
        const words = full.split(/\s+/);
        if (words.length >= 3 && /(red|blue|white|golden|trail|maple)/i.test(words[words.length - 2])) return words.slice(-2).join(' ');
        return words[words.length - 1];
      }
      return code || 'Team';
    };
    // Dec 15: a 3-letter ticker code can collide between clubs (e.g. ITT = Al-Ettifaq in Kalshi, "Al Ittihad" in
    // the code map). When the code-map name shares no word with the real matchup text, trust the matchup text.
    const _lgbGeneric = /^(al|fc|cf|sc|ac|afc|city|united|utd|real|club|sporting|de|la|el|the|st|saint)$/i;
    const _lgbWords = (s) => String(s || '').toLowerCase().split(/[^a-z0-9\u00c0-\u024f]+/).filter(w => w.length >= 3 && !_lgbGeneric.test(w));
    const _lgbAgrees = (name, full) => {
      if (!full) return true;
      const nw = _lgbWords(name), fw = _lgbWords(full);
      if (!nw.length || !fw.length) return true;
      return nw.some(a => fw.some(b => a.includes(b) || b.includes(a)));
    };
    const _lgbFullName = (full) => isSoc ? full.replace(/\s+FC$/i, '').trim() : full;
    let awayName = shortName(awayCode, awayFull);
    let homeName = shortName(homeCode, homeFull);
    let awayLogoCode = awayCode, homeLogoCode = homeCode;
    if (awayFull && !_lgbAgrees(awayName, awayFull)) { awayName = _lgbFullName(awayFull); awayLogoCode = ''; }
    if (homeFull && !_lgbAgrees(homeName, homeFull)) { homeName = _lgbFullName(homeFull); homeLogoCode = ''; }
    const awayLogo = lgbTeamLogoUrl(awayLogoCode, awayFull || awayName, sp, isSoc);
    const homeLogo = lgbTeamLogoUrl(homeLogoCode, homeFull || homeName, sp, isSoc);
    return { awayName, homeName, awayLogo, homeLogo, fallbackTitle: rawM || `${awayCode} @ ${homeCode}` };
  };
  const legHit=l=>l&&(l.is_hit===true||l.status==='WON'||l.status==='HIT');
  window.__lgbOpen=window.__lgbOpen||{};
  window.lgbToggleStake=function(){const b=document.getElementById('ladder-stake-config-bar');if(!b)return;b.style.display=(b.style.display==='none'?'':'none');if(b.style.display!=='none')b.scrollIntoView({behavior:'smooth',block:'nearest'});};
  window.getActiveLadderData = function() {
    const lType = (window.__currentLadderType === 'DAILY_SINGLES' || window.__currentLadderType === 'SPEEDRUN_3H') ? 'SHADOW_INCOME' : (window.__currentLadderType || 'STANDARD');
    if (lType === 'COMPOUNDER_100') {
      if (window.__rollover90Data && window.__rollover90Data.challenge) return window.__rollover90Data;
      try {
        const raw = localStorage.getItem(`${LADDER_CACHE_KEY}_COMPOUNDER_100`) || localStorage.getItem('sports_ladder_cache_COMPOUNDER_100');
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && parsed.challenge) {
            window.__rollover90Data = parsed;
            return parsed;
          }
        }
      } catch(_) {}
      return window.__rollover90Data || null;
    }
    if (lType === 'SHADOW_INCOME') return window.__shadowIncomeData || null;
    return window.__ladderData || null;
  };

  window.triggerStepWaveResearch = async function(stepNum, ladderType, btn) {
    if (btn) {
      btn.disabled = true;
      btn.textContent = '⏳ Researching…';
    }
    try {
      const tok = localStorage.getItem('token') || localStorage.getItem('auth_token') || '';
      const r = await fetch((window.API_BASE_URL || '') + '/api/engine/sports/ladder/research_step', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(tok ? { 'Authorization': 'Bearer ' + tok } : {}) },
        body: JSON.stringify({ step_number: stepNum, ladder_type: ladderType })
      });
      if (r.ok && typeof window.loadSportsLadder === 'function') {
        await window.loadSportsLadder(true);
      }
    } catch (e) {
      console.error('triggerStepWaveResearch error:', e);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = '🔍 Research Wave';
      }
    }
  };

  window.lgbToggleRow=function(n){
    window.__lgbOpen = window.__lgbOpen || {};
    const content = document.getElementById('lgb-step-content-' + n);
    const btn = document.getElementById('lgb-step-toggle-btn-' + n);
    if (content) {
      const isVisible = (content.style.display !== 'none');
      const nextOpen = !isVisible;
      content.style.display = nextOpen ? 'block' : 'none';
      if (btn) btn.textContent = nextOpen ? '▲ Hide' : '▼ View';
      window.__lgbOpen[n] = nextOpen;
      return;
    }
    // Fallback if content DOM element is missing
    window.__lgbOpen[n] = !window.__lgbOpen[n];
    const activeData = window.getActiveLadderData ? window.getActiveLadderData() : (window.__currentLadderType === 'COMPOUNDER_100' ? window.__rollover90Data : window.__ladderData);
    if (activeData && typeof renderLadderGameBoard === 'function') {
      renderLadderGameBoard(activeData);
    }
  };

  window.lgbToggleAllRows=function(){
    window.__lgbOpen = window.__lgbOpen || {};
    window.__lgbAllOpen = !window.__lgbAllOpen;
    const targetDisplay = window.__lgbAllOpen ? 'block' : 'none';
    const targetText = window.__lgbAllOpen ? '▲ Hide' : '▼ View';
    const toggleAllText = document.getElementById('lgb-toggle-all-text');
    if (toggleAllText) {
      toggleAllText.textContent = window.__lgbAllOpen ? '▾ Collapse All' : '▸ Expand All';
    }

    const contents = document.querySelectorAll('.lgb-step-content');
    if (contents.length > 0) {
      contents.forEach(content => {
        content.style.display = targetDisplay;
        const stepNum = content.id.replace('lgb-step-content-', '');
        window.__lgbOpen[stepNum] = window.__lgbAllOpen;
        const btn = document.getElementById('lgb-step-toggle-btn-' + stepNum);
        if (btn) btn.textContent = targetText;
      });
      return;
    }

    // Fallback if contents not yet rendered in DOM
    const activeData = window.getActiveLadderData ? window.getActiveLadderData() : (window.__currentLadderType === 'COMPOUNDER_100' ? window.__rollover90Data : window.__ladderData);
    if (activeData && activeData.roadmap) {
      activeData.roadmap.forEach(s => {
        window.__lgbOpen[s.step_number] = window.__lgbAllOpen;
      });
      if (typeof renderLadderGameBoard === 'function') {
        renderLadderGameBoard(activeData);
      }
    }
  };

  // --------------------------------------------------------------------------
  // Top 5 Daily Single-Leg Trader View & Actions
  // --------------------------------------------------------------------------

  // =========================================================================
  // SHADOW INCOME AGENT: 2-STAGE HYBRID SPRINT & DAILY WAGE HARVEST ENGINE
  // =========================================================================

  window.renderDailySinglesBoard = function(data) {
    // Alias to shadow income board
    window.renderShadowIncomeBoard(data);
  };

  window.renderShadowIncomeBoard = function(data) {
    const top = document.getElementById('lgb-top');
    const bot = document.getElementById('lgb-bottom');
    if (!top || !data) return;
    window.__shadowIncomeData = data;
    if (typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('SHADOW_INCOME')) {
      const fb = typeof window.getFirstVisibleLadderTab === 'function' ? window.getFirstVisibleLadderTab() : null;
      if (fb && fb !== 'SHADOW_INCOME' && typeof window.switchLadderType === 'function') {
        window.switchLadderType(fb);
      } else if (typeof window.applySportsLadderTabVisibility === 'function') {
        window.applySportsLadderTabVisibility();
      }
      return;
    }
    if (bot) bot.innerHTML = '';
    try { window.syncSportsUniverseBar(); } catch(_) {}

    const isEnabled = Boolean(data.is_enabled);
    const stage = String(data.stage || 'SPRINT').toUpperCase();
    const bankroll = Number(data.bankroll || 5.0);
    const dailyTarget = Number(data.daily_target || 500.0);
    const realizedPnl = Number(data.realized_pnl || 0.0);
    const progressPct = Number(data.progress_pct || 0.0);
    const hourlyRate = Number(data.hourly_rate || 0.0);
    const isLocked = Boolean(data.target_locked);
    const harvestStake = Number(data.harvest_stake || 2.50);
    const maxOpenTrades = Number(data.max_open_trades || 2);
    const openTradesCount = Number(data.open_trades_count || 0);
    const isAtMaxTrades = (openTradesCount >= maxOpenTrades);
    const todayDayType = String(data.today_day_type || 'WEEKDAY').toUpperCase();
    const todayTargetTrades = Number(data.today_target_trades || (todayDayType === 'WEEKEND' ? 8 : 5));
    const circuitBreakerActive = Boolean(data.circuit_breaker_active);
    const allPicks = data.picks || [];
    // Strict client-side guard: enforce 55-78 cent high-conviction window for unplaced Shadow Income legs while preserving placed & settled history
    const picks = allPicks.filter(p => {
      const st = String(p.status || '').toUpperCase();
      if (p.is_placed || st === 'PLACED' || st === 'IN_PLAY' || st.startsWith('SETTLED') || st === 'CLOSED') return true;
      const pr = Number(p.price || 0);
      return pr >= 0.55 && pr <= 0.78;
    });

    const okDate = s => { if (!s) return null; const d = new Date(s); return isNaN(d) ? null : d; };
    const tm = s => { const d = okDate(s); return d ? d.toLocaleDateString(undefined, {month:'short',day:'numeric'}) + ' · ' + d.toLocaleTimeString(undefined, {hour:'numeric',minute:'2-digit'}) : 'Today'; };
    const esc = s => String(s||'').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
    const ic = s => ({'NBA':'🏀','NFL':'🏈','MLB':'⚾','NHL':'🏒','SOC':'⚽','TEN':'🎾','UFC':'🥊','NCAAF':'🏈'}[(s||'').toUpperCase()] || '🎯');

    const cardsHtml = picks.map(p => {
      const rank = p.rank_num || 1;
      const sport = (p.sport || 'SPORTS').toUpperCase();
      const price = Number(p.price || 0.75);
      const oddsPct = p.live_odds_pct || p.odds_pct || Math.round(price * 100);
      const conf = Number(p.model_prob || oddsPct);
      const edge = Number(p.edge_pct || 0);
      const hitRate = Number(p.historical_hit_rate || 85.0);
      const wager = Number(p.wager || 250.0);
      const profitOnWin = Number(p.net_profit_on_win || 100.0);
      const startTime = tm(p.start_time);
      const thesis = esc(p.thesis || 'High-certainty +EV value single.');
      const isPlaced = Boolean(p.is_placed || p.status === 'PLACED' || p.status === 'IN_PLAY' || p.order_id);
      const isLive = Boolean(p.is_live || p.live_status === 'LIVE');
      const isFinal = Boolean(p.is_final || p.live_status === 'FINAL');
      const liveClock = esc(p.live_clock || '');
      const liveScore = esc(p.live_score || '');

      const isSettledWin = (p.status === 'SETTLED_WIN');
      const isSettledLoss = (p.status === 'SETTLED_LOSS');

      const waveBadge = p.wave_num ? `
        <span style="font-size: 8.5px; font-family: monospace; font-weight: 800; background: rgba(168,85,247,0.18); color: #c084fc; border: 1px solid rgba(168,85,247,0.35); padding: 1.5px 5px; border-radius: 4px; white-space: nowrap; flex-shrink: 0;" title="${esc(p.wave_title || '')} (${esc(p.wave_window || '')})">
          WAVE ${p.wave_num}
        </span>
      ` : '';

      let liveBadge = '';
      if (isSettledWin) {
        liveBadge = `<span style="font-size: 8.5px; font-family: monospace; font-weight: 800; background: rgba(16,185,129,0.2); color: #34d399; border: 1px solid rgba(16,185,129,0.4); padding: 1.5px 6px; border-radius: 4px; white-space: nowrap; flex-shrink: 0;">✓ WIN</span>`;
      } else if (isSettledLoss) {
        liveBadge = `<span style="font-size: 8.5px; font-family: monospace; font-weight: 800; background: rgba(239,68,68,0.2); color: #f87171; border: 1px solid rgba(239,68,68,0.4); padding: 1.5px 6px; border-radius: 4px; white-space: nowrap; flex-shrink: 0;">✕ LOSS</span>`;
      } else if (isLive) {
        liveBadge = `<span style="font-size: 8.5px; font-family: monospace; font-weight: 800; background: rgba(34,197,94,0.2); color: #4ade80; border: 1px solid rgba(34,197,94,0.4); padding: 1.5px 6px; border-radius: 4px; display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; flex-shrink: 0;"><span style="width: 5px; height: 5px; border-radius: 50%; background: #22c55e; animation: pulse 1.5s infinite;"></span>LIVE</span>`;
      } else if (isFinal) {
        liveBadge = `<span style="font-size: 8.5px; font-family: monospace; font-weight: 800; background: rgba(148,163,184,0.15); color: #94a3b8; border: 1px solid rgba(148,163,184,0.3); padding: 1.5px 6px; border-radius: 4px; white-space: nowrap; flex-shrink: 0;">FINAL</span>`;
      } else if (isPlaced) {
        liveBadge = `<span style="font-size: 8.5px; font-family: monospace; font-weight: 800; background: rgba(56,189,248,0.15); color: #38bdf8; border: 1px solid rgba(56,189,248,0.35); padding: 1.5px 6px; border-radius: 4px; white-space: nowrap; flex-shrink: 0;">PLACED</span>`;
      }

      let scoreChip = '';
      if ((isLive || isFinal || liveScore) && liveScore) {
        scoreChip = `<span style="font-size: 8.5px; font-family: monospace; font-weight: 700; color: #38bdf8; background: rgba(56,189,248,0.12); border: 1px solid rgba(56,189,248,0.25); padding: 1px 6px; border-radius: 4px; white-space: nowrap; flex-shrink: 0;">${liveScore}${liveClock ? ' (' + liveClock + ')' : ''}</span>`;
      }

      let actionBtn = '';
      if (isSettledWin) {
        actionBtn = `
          <span style="font-size: 8.5px; font-family: monospace; color: #34d399; background: rgba(16,185,129,0.15); border: 1px solid rgba(16,185,129,0.35); padding: 3px 8px; border-radius: 6px; font-weight: 800; white-space: nowrap;">
            ✓ +$${profitOnWin.toFixed(2)}
          </span>
        `;
      } else if (isSettledLoss) {
        actionBtn = `
          <span style="font-size: 8.5px; font-family: monospace; color: #f87171; background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.35); padding: 3px 8px; border-radius: 6px; font-weight: 800; white-space: nowrap;">
            SETTLED
          </span>
        `;
      } else if (isPlaced) {
        actionBtn = `
          <span style="font-size: 8.5px; font-family: monospace; color: #22c55e; background: rgba(34,197,94,0.1); border: 1px solid rgba(34,197,94,0.25); padding: 3px 8px; border-radius: 6px; font-weight: 800; display: inline-flex; align-items: center; gap: 4px; white-space: nowrap;">
            <span style="width: 5px; height: 5px; border-radius: 50%; background: #22c55e;"></span>
            IN PLAY
          </span>
        `;
      } else if (isAtMaxTrades) {
        actionBtn = `
          <span style="font-size: 8.5px; font-family: monospace; color: #94a3b8; background: rgba(148,163,184,0.1); border: 1px solid rgba(148,163,184,0.25); padding: 3px 8px; border-radius: 6px; font-weight: 800; white-space: nowrap;" title="Max ${maxOpenTrades} open trades active. Wait for settlement.">
            MAX ${maxOpenTrades} OPEN
          </span>
        `;
      } else {
        actionBtn = `
          <button type="button" onclick="executeShadowIncomePick(${rank})" style="background: rgba(34,197,94,0.15); border: 1px solid rgba(34,197,94,0.35); color: #22c55e; font-size: 9.5px; font-weight: 800; text-transform: uppercase; padding: 3px 10px; border-radius: 6px; cursor: pointer; transition: all 0.2s; white-space: nowrap;" onmouseover="this.style.background='rgba(34,197,94,0.3)'" onmouseout="this.style.background='rgba(34,197,94,0.15)'">
            Harvest
          </button>
        `;
      }

      const siTkU = String(p.ticker || '').toUpperCase();
      const siIsPlayerProp = Boolean(p.player_name || /PTS|AST|REB|3PT|NHLAST|NHLGOAL|PASSYDS|RUSHYDS|RECYDS|REC|ANYTD|SOG/i.test(siTkU));
      const siSpL = String(sport || '').toLowerCase();
      const siSlug = siSpL.includes('nhl') ? 'nhl' : (siSpL.includes('nfl') ? 'nfl' : (siSpL.includes('mlb') ? 'mlb' : 'nba'));
      const siPlayerName = String(p.player_name || p.pick_name || '').replace(/^(?:YES|NO)\s*·\s*/i, '').split(/:|\s+(?:Under|Over|U\d|O\d|\d+\+)/i)[0].trim();
      const siCacheMap = (window._lgbHeadshotCache = window._lgbHeadshotCache || {});
      const siHeadshot = String(p.player_headshot || p.headshot_url || siCacheMap[siPlayerName] || '').trim();
      const siImgId = `lgb-si-pimg-${String(p.ticker || rank).replace(/[^a-zA-Z0-9]/g, '')}`;
      if (siIsPlayerProp && !siHeadshot && siPlayerName && siCacheMap[siPlayerName] === undefined) {
        siCacheMap[siPlayerName] = '';
        fetch(`https://site.web.api.espn.com/apis/common/v3/search?query=${encodeURIComponent(siPlayerName)}&limit=1&type=player`)
          .then(r => r.ok ? r.json() : null)
          .then(d => {
            const item = d?.items?.[0];
            const pid = item?.id;
            const url = item?.headshot?.href || (pid ? `https://a.espncdn.com/i/headshots/${siSlug}/players/full/${pid}.png` : '');
            if (!url) return;
            siCacheMap[siPlayerName] = url;
            const el = document.getElementById(siImgId);
            if (el) { el.src = url; el.style.display = 'block'; }
          }).catch(() => {});
      }
      const siHistNote = String(p.history_note || p.l10_note || '').trim();

      return `
        <div class="lgb-single-card" style="border: 1px solid ${isPlaced ? 'rgba(34,197,94,0.35)' : 'rgba(255,255,255,0.08)'}; background: ${isPlaced ? 'linear-gradient(135deg, rgba(13,21,39,0.92) 0%, rgba(16,40,32,0.42) 100%)' : 'linear-gradient(180deg, rgba(16,23,39,0.92) 0%, rgba(11,16,28,0.96) 100%)'}; backdrop-filter: blur(16px); border-radius: 12px; padding: 12px 14px; margin-bottom: 10px; display: flex; flex-direction: column; gap: 9px; position: relative;">
          <!-- Header Row -->
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; min-width: 0;">
            <div style="display: flex; align-items: center; gap: 6px; min-width: 0; flex-wrap: nowrap; overflow: hidden;">
              <span style="font-size: 11.5px; font-weight: 900; color: #38bdf8; font-family: monospace; flex-shrink: 0;">#${rank}</span>
              <span style="font-size: 11px; flex-shrink: 0;">${ic(sport)}</span>
              <span style="font-size: 10px; font-weight: 800; color: #cbd5e1; letter-spacing: 0.04em; text-transform: uppercase; flex-shrink: 0;">${esc(sport)}</span>
              ${waveBadge}
              ${liveBadge}
            </div>
            <div style="display: flex; align-items: center; gap: 6px; flex-shrink: 0;">
              ${scoreChip}
              <span style="font-size: 9px; font-family: monospace; font-weight: 800; background: rgba(56,189,248,0.12); color: #38bdf8; border: 1px solid rgba(56,189,248,0.28); padding: 2px 6px; border-radius: 5px; white-space: nowrap;">L10/H2H ${Math.round(hitRate)}%</span>
              <span style="font-size: 9.5px; font-family: monospace; color: #94a3b8; white-space: nowrap;">${startTime}</span>
            </div>
          </div>

          <!-- Main Pick Row -->
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 10px; min-width: 0;">
            <div style="display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1;">
              ${siIsPlayerProp ? `<img id="${siImgId}" src="${esc(siHeadshot)}" alt="" style="${siHeadshot ? '' : 'display:none;'}width:54px;height:42px;border-radius:7px;object-fit:contain;object-position:bottom center;flex-shrink:0;filter:drop-shadow(0 2px 4px rgba(0,0,0,0.45))" onerror="this.style.display='none'">` : ''}
              <div style="display: flex; flex-direction: column; gap: 2px; min-width: 0;">
                <div style="font-size: 13px; font-weight: 800; color: #ffffff; line-height: 1.25; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
                  ${esc(p.pick_name)}
                </div>
                ${(() => {
                  const sub = String(p.matchup || p.title || '').trim();
                  const pn = String(p.pick_name || '').trim();
                  const subU = sub.toUpperCase();
                  const pnU = pn.toUpperCase();
                  const isDupProp = !sub || subU === pnU || (siIsPlayerProp && siPlayerName && subU.includes(siPlayerName.toUpperCase()));
                  if (!isDupProp) {
                    return `<div style="font-size: 10.5px; color: #94a3b8; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">${esc(sub)}</div>`;
                  }
                  const mTk = String(p.ticker || '').toUpperCase().match(/-\d{2}[A-Z]{3}\d{2}([A-Z]{2,4})([A-Z]{2,4})(?:-|$)/);
                  if (mTk) {
                    return `<div style="font-size: 10.5px; color: #94a3b8; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">${esc(mTk[1])} @ ${esc(mTk[2])}</div>`;
                  }
                  return '';
                })()}
              </div>
            </div>
            <div style="display: flex; align-items: center; gap: 4px; padding: 4px 9px; border-radius: 999px; background: rgba(34,197,94,0.10); border: 1px solid rgba(34,197,94,0.28); flex-shrink: 0;">
              <span style="font-size: 9.5px; font-weight: 900; color: #86efac;">${esc(String(p.side || 'YES').toUpperCase())}</span>
              <span class="tn" style="font-size: 12px; font-family: monospace; font-weight: 900; color: #22c55e;">${oddsPct}¢</span>
            </div>
          </div>

          <!-- Analysis / L10+H2H Row -->
          <div style="font-size: 10px; color: #cbd5e1; line-height: 1.4; padding: 6px 9px; border-radius: 8px; background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.05); white-space: normal; word-break: break-word;">
            ${esc(siHistNote || thesis)}
          </div>

          <!-- Footer Row: Financial Strip & Action Button -->
          <div style="display: flex; justify-content: space-between; align-items: center; padding-top: 7px; border-top: 1px solid rgba(255,255,255,0.06); gap: 8px;">
            <div style="display: flex; gap: 12px; font-size: 9.5px; font-family: monospace; flex-wrap: wrap;">
              <span><span style="color: #64748b;">WAGER</span> <strong style="color: #e2e8f0;">$${wager.toFixed(2)}</strong></span>
              <span><span style="color: #64748b;">PROFIT</span> <strong style="color: #22c55e;">+$${profitOnWin.toFixed(2)}</strong></span>
              <span><span style="color: #64748b;">EDGE</span> <strong style="color: #38bdf8;">+${edge.toFixed(1)}%</strong></span>
            </div>

            <div style="flex-shrink: 0;">
              ${actionBtn}
            </div>
          </div>
        </div>
      `;
    }).join('');

    const statusBadge = isLocked 
      ? '<span class="px-2 py-0.5 rounded-full text-[9px] font-mono font-bold uppercase tracking-wider bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 whitespace-nowrap shrink-0">LOCKED</span>'
      : (isEnabled 
          ? '<span class="px-2 py-0.5 rounded-full text-[9px] font-mono font-bold uppercase tracking-wider bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 flex items-center gap-1 whitespace-nowrap shrink-0"><span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>LIVE</span>'
          : '<span class="px-2 py-0.5 rounded-full text-[9px] font-mono font-bold uppercase tracking-wider bg-white/10 text-gray-400 border border-white/15 whitespace-nowrap shrink-0">PAUSED</span>');
    const stagePill = '';
    window.__lgbRenderSig = null;
    window.__donRenderSig = null;
    top.innerHTML = `<div class="lgb shadow-income">

      

      <!-- HERO HUD: Daily Wage Tracker & Progress Bar -->
      <div class="bg-[#0c1322]/90 border-b border-cyan-500/25 rounded-none p-4 sm:p-5 shadow-[0_10px_30px_rgba(0,0,0,0.5)] mb-4 mt-0 select-none" style="border-radius:0 !important;border-left:0 !important;border-right:0 !important;border-top:0 !important;margin-top:0 !important;width:100% !important;box-sizing:border-box !important;">
        <!-- Header row (Zero Cut-Off Guarantee) -->
        <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; flex-wrap: wrap;">
          <div style="display: flex; align-items: center; gap: 6px; flex-shrink: 0;">
            <h3 style="font-size: 13.5px; font-weight: 900; color: #ffffff; letter-spacing: 0.5px; text-transform: uppercase; white-space: nowrap !important; flex-shrink: 0 !important; overflow: visible !important; text-overflow: clip !important; margin: 0;">DAILY SINGLES</h3>
            ${stagePill}
          </div>
          <div style="display: flex; align-items: center; gap: 5px; flex-shrink: 0; margin-left: auto;">
            ${statusBadge}
            <button type="button" class="lgb-action-pill cfg" onclick="openShadowIncomeCustomizerModal()" style="padding: 4px 10px; font-size: 10px; white-space: nowrap; flex-shrink: 0;">⚙️ Customize</button>
            <button type="button" onclick="toggleShadowIncomeAutonomous()" class="px-2.5 py-1 rounded-lg text-[9.5px] font-extrabold uppercase tracking-wider transition-all active:scale-95 cursor-pointer ${isEnabled ? 'bg-red-500/15 text-red-400 border border-red-500/30 hover:bg-red-500/25' : 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 hover:bg-emerald-500/25'}" style="white-space: nowrap; flex-shrink: 0;">
              ${isEnabled ? 'STOP' : 'START AUTO'}
            </button>
          </div>
        </div>
        
        <!-- Mission Subtitle -->
        <div class="text-[11px] text-gray-400 font-medium mb-3 truncate">
          Sole Mission: Compound Bankroll & Harvest <strong class="text-emerald-400 font-bold">$${dailyTarget.toFixed(0)}/Day</strong>
        </div>
        <!-- Organized Grid Balance & Stat Cards -->
        <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 12px; width: 100%; box-sizing: border-box;">
          <!-- Card 1: Bankroll & Breakdown -->
          <div style="background: rgba(0,0,0,0.35); padding: 10px 12px; border-radius: 12px; border: 1px solid rgba(255,255,255,0.06); display: flex; flex-direction: column; justify-content: space-between; min-width: 0;">
            <div style="display: flex; align-items: center; justify-content: space-between; gap: 4px; margin-bottom: 3px;">
              <span style="font-size: 9px; color: #64748b; font-family: monospace; font-weight: 700; text-transform: uppercase;">Bankroll</span>
              <span style="font-size: 7.5px; font-weight: 800; color: #38bdf8; background: rgba(56,189,248,0.15); border: 1px solid rgba(56,189,248,0.3); padding: 0.5px 4px; border-radius: 3px;">ALLOTTED</span>
            </div>
            <div style="font-size: 17px; font-weight: 900; color: #38bdf8; font-family: monospace; line-height: 1.2;">
              $${bankroll.toFixed(2)}
            </div>
            <div style="font-size: 9px; font-weight: 600; color: #94a3b8; font-family: monospace; margin-top: 3px; display: flex; flex-direction: column; gap: 1px;">
              <span>$${Number(data.available_bankroll ?? bankroll).toFixed(2)} Avail</span>
              <span>$${Number(data.in_play_wager || 0).toFixed(2)} In-Play</span>
            </div>
          </div>

          <!-- Card 2: Today's Harvest -->
          <div style="background: rgba(0,0,0,0.35); padding: 10px 12px; border-radius: 12px; border: 1px solid rgba(255,255,255,0.06); display: flex; flex-direction: column; justify-content: space-between; text-align: center; min-width: 0;">
            <div style="font-size: 9px; color: #64748b; font-family: monospace; font-weight: 700; text-transform: uppercase; margin-bottom: 3px;">Harvest</div>
            <div style="font-size: 17px; font-weight: 900; color: ${realizedPnl >= 0 ? '#22c55e' : '#f87171'}; font-family: monospace; line-height: 1.2;">
              ${realizedPnl >= 0 ? '+' : ''}$${realizedPnl.toFixed(2)}
            </div>
            <div style="font-size: 9px; font-weight: 600; color: #64748b; font-family: monospace; margin-top: 3px;">
              Goal: $${dailyTarget.toFixed(0)}
            </div>
          </div>

          <!-- Card 3: Equivalent Wage -->
          <div style="background: rgba(0,0,0,0.35); padding: 10px 12px; border-radius: 12px; border: 1px solid rgba(255,255,255,0.06); display: flex; flex-direction: column; justify-content: space-between; text-align: right; min-width: 0;">
            <div style="font-size: 9px; color: #64748b; font-family: monospace; font-weight: 700; text-transform: uppercase; margin-bottom: 3px;">Equiv Wage</div>
            <div style="font-size: 17px; font-weight: 900; color: #a855f7; font-family: monospace; line-height: 1.2;">
              $${hourlyRate.toFixed(2)}<span style="font-size: 10px; font-weight: 700; color: #94a3b8;">/hr</span>
            </div>
            <div style="font-size: 9px; font-weight: 600; color: #64748b; font-family: monospace; margin-top: 3px;">
              8hr Rate
            </div>
          </div>
        </div>

        <!-- Schedule Cadence & Velocity Bar -->
        <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 12px; padding: 7px 11px; background: rgba(0,0,0,0.3); border: 1px solid rgba(255,255,255,0.06); border-radius: 8px; font-family: monospace; font-size: 9.5px; box-sizing: border-box;">
          <div style="display: flex; align-items: center; gap: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
            <span style="color: #c084fc; font-weight: 800;">⚡ CADENCE:</span>
            <span style="color: #e2e8f0; font-weight: 700;">${todayDayType}</span>
            <span style="color: #64748b;">·</span>
            <span style="color: #38bdf8;">Goal: ${todayTargetTrades} Waves/Day</span>
            <span style="color: #64748b;">·</span>
            <span style="color: #94a3b8;">Waterfall Velocity Active</span>
          </div>
          ${circuitBreakerActive ? `
            <span style="color: #f87171; font-weight: 800; background: rgba(239,68,68,0.18); border: 1px solid rgba(239,68,68,0.35); padding: 1.5px 6px; border-radius: 4px; white-space: nowrap; font-size: 8.5px;">
              ⚠️ CIRCUIT BREAKER: 2 LOSSES TODAY
            </span>
          ` : `
            <span style="color: #22c55e; font-weight: 700; white-space: nowrap; font-size: 8.5px; display: inline-flex; align-items: center; gap: 4px;">
              <span style="width: 5px; height: 5px; border-radius: 50%; background: #22c55e;"></span>
              IN CADENCE
            </span>
          `}
        </div>

        <!-- Visual Progress Bar -->
        <div>
          <div style="display: flex; justify-content: space-between; font-size: 10px; font-family: monospace; margin-bottom: 4px;">
            <span style="color: #94a3b8;">Daily Wage Progress</span>
            <strong style="color: #38bdf8;">${progressPct.toFixed(1)}% of $${dailyTarget.toFixed(2)} Goal</strong>
          </div>
          <div style="width: 100%; height: 8px; background: rgba(0,0,0,0.5); border-radius: 999px; overflow: hidden; border: 1px solid rgba(255,255,255,0.08);">
            <div style="width: ${progressPct}%; height: 100%; background: linear-gradient(90deg, #38bdf8 0%, #22c55e 100%); border-radius: 999px; transition: width 0.4s ease;"></div>
          </div>
        </div>
      </div>

      <!-- Action Bar & Single Harvest Cards -->
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; padding: 0 10px; flex-wrap: wrap; gap: 8px; box-sizing: border-box;">
        <div style="display: flex; align-items: center; gap: 8px;">
          <span style="font-size: 12px; font-weight: 800; color: #e2e8f0; text-transform: uppercase; letter-spacing: 0.5px;">
            Curated Velocity Plays (${picks.length}) · Cadence: ${todayDayType} (${todayTargetTrades} Waves)
          </span>
          <!-- Prominent Open Trades Tracker Pill -->
          <span style="font-size: 10px; font-family: monospace; font-weight: 800; padding: 2px 7px; border-radius: 6px; ${isAtMaxTrades ? 'background: rgba(239,68,68,0.15); color: #f87171; border: 1px solid rgba(239,68,68,0.35);' : 'background: rgba(56,189,248,0.12); color: #38bdf8; border: 1px solid rgba(56,189,248,0.28);'}">
            ⚡ ${openTradesCount}/${maxOpenTrades} OPEN
          </span>
        </div>
        <button type="button" onclick="executeAllShadowIncome()" ${(isAtMaxTrades || circuitBreakerActive) ? 'disabled' : ''} style="background: ${(isAtMaxTrades || circuitBreakerActive) ? 'rgba(148,163,184,0.1)' : 'rgba(56,189,248,0.15)'}; border: 1px solid ${(isAtMaxTrades || circuitBreakerActive) ? 'rgba(148,163,184,0.25)' : 'rgba(56,189,248,0.35)'}; color: ${(isAtMaxTrades || circuitBreakerActive) ? '#94a3b8' : '#38bdf8'}; font-size: 10px; font-weight: 800; text-transform: uppercase; padding: 4px 12px; border-radius: 8px; cursor: ${(isAtMaxTrades || circuitBreakerActive) ? 'not-allowed' : 'pointer'};">
          ${circuitBreakerActive ? 'Circuit Breaker Active (2 Losses)' : (isAtMaxTrades ? 'Max ' + maxOpenTrades + ' Trades Open' : 'Harvest All Pending')}
        </button>
      </div>

      <div class="lgb-singles-list" style="padding: 0 10px; box-sizing: border-box;">
        ${cardsHtml}
      </div>
    </div>
    `;
    if (typeof window.applySportsLadderTabVisibility === 'function') {
      window.applySportsLadderTabVisibility();
    }
  };

  window.toggleShadowIncomeAutonomous = async function() {
    try {
      const uid = window.currentUserId || 7;
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/toggle?user_id=${uid}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      });
      if (res.ok) {
        loadShadowIncomeData();
      }
    } catch(e) {
      console.error('[ShadowIncome] Toggle error:', e);
    }
  };

  window.__shadowIncomeModalState = {
    bankroll: 2.50,
    stage_mode: 'AUTO',
    daily_wage_target: 100,
    harvest_stake_size: 2.50,
    risk_pct_per_trade: 5,
    max_open_trades: 4,
    weekday_target_trades: 5,
    weekend_target_trades: 8,
    auto_lock_on_target: 1
  };

  window.openShadowIncomeCustomizerModal = function() {
    const modal = document.getElementById('shadow-income-customizer-modal');
    if (!modal) return;
    const d = window.__shadowIncomeData || {};
    window.__shadowIncomeModalState = {
      bankroll: Number(d.bankroll ?? d.current_bankroll ?? 2.50),
      stage_mode: String(d.stage_mode || 'AUTO').toUpperCase(),
      daily_wage_target: Number(d.daily_wage_target ?? d.daily_target ?? 100),
      harvest_stake_size: Number(d.harvest_stake_size ?? d.harvest_stake ?? 2.50),
      risk_pct_per_trade: Number(d.risk_pct_per_trade || 5),
      max_open_trades: Number(d.max_open_trades || 4),
      weekday_target_trades: Number(d.weekday_target_trades || 5),
      weekend_target_trades: Number(d.weekend_target_trades || 8),
      auto_lock_on_target: Number(d.auto_lock_on_target !== undefined ? d.auto_lock_on_target : 1)
    };
    const bnkInp = document.getElementById('si-modal-bankroll-input');
    const tgtInp = document.getElementById('si-modal-target-input');
    const stkInp = document.getElementById('si-modal-stake-input');
    const rskInp = document.getElementById('si-modal-risk-input');
    const wkdInp = document.getElementById('si-modal-weekday-input');
    const wkeInp = document.getElementById('si-modal-weekend-input');
    const lockChk = document.getElementById('si-modal-autolock');

    if (bnkInp) bnkInp.value = window.__shadowIncomeModalState.bankroll;
    if (tgtInp) tgtInp.value = window.__shadowIncomeModalState.daily_wage_target;
    if (stkInp) stkInp.value = window.__shadowIncomeModalState.harvest_stake_size;
    if (rskInp) rskInp.value = window.__shadowIncomeModalState.risk_pct_per_trade;
    if (wkdInp) wkdInp.value = window.__shadowIncomeModalState.weekday_target_trades;
    if (wkeInp) wkeInp.value = window.__shadowIncomeModalState.weekend_target_trades;
    if (lockChk) lockChk.checked = Boolean(window.__shadowIncomeModalState.auto_lock_on_target);

    if (typeof window.syncShadowIncomeModalVisuals === 'function') {
      window.syncShadowIncomeModalVisuals();
    }
    modal.classList.add('open');
    document.body.style.overflow = 'hidden';
  };

  window.closeShadowIncomeCustomizerModal = function() {
    const modal = document.getElementById('shadow-income-customizer-modal');
    if (modal) modal.classList.remove('open');
    document.body.style.overflow = '';
  };

  window.setShadowIncomeBankroll = function(val) {
    window.__shadowIncomeModalState.bankroll = Number(val);
    const inp = document.getElementById('si-modal-bankroll-input');
    if (inp) inp.value = val;
    window.syncShadowIncomeModalVisuals();
  };

  window.setShadowIncomeStageMode = function(mode) {
    window.__shadowIncomeModalState.stage_mode = String(mode || 'AUTO').toUpperCase();
    window.syncShadowIncomeModalVisuals();
  };

  window.setShadowIncomeTarget = function(val) {
    window.__shadowIncomeModalState.daily_wage_target = Number(val);
    const inp = document.getElementById('si-modal-target-input');
    if (inp) inp.value = val;
    window.syncShadowIncomeModalVisuals();
  };

  window.setShadowIncomeStake = function(val) {
    window.__shadowIncomeModalState.harvest_stake_size = Number(val);
    const inp = document.getElementById('si-modal-stake-input');
    if (inp) inp.value = val;
    window.syncShadowIncomeModalVisuals();
  };

  window.setShadowIncomeRiskPct = function(val) {
    window.__shadowIncomeModalState.risk_pct_per_trade = Number(val);
    const inp = document.getElementById('si-modal-risk-input');
    if (inp) inp.value = val;
    window.syncShadowIncomeModalVisuals();
  };

  window.setShadowIncomeMaxOpen = function(val) {
    window.__shadowIncomeModalState.max_open_trades = Number(val);
    window.syncShadowIncomeModalVisuals();
  };

  window.syncShadowIncomeModalVisuals = function() {
    const st = window.__shadowIncomeModalState;
    document.querySelectorAll('[data-si-bankroll]').forEach(btn => {
      btn.classList.toggle('active', Number(btn.dataset.siBankroll) === Number(st.bankroll));
    });
    document.querySelectorAll('[data-si-stage]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.siStage === st.stage_mode);
    });
    document.querySelectorAll('[data-si-target]').forEach(btn => {
      btn.classList.toggle('active', Number(btn.dataset.siTarget) === Number(st.daily_wage_target));
    });
    document.querySelectorAll('[data-si-stake]').forEach(btn => {
      btn.classList.toggle('active', Number(btn.dataset.siStake) === Number(st.harvest_stake_size));
    });
    document.querySelectorAll('[data-si-risk]').forEach(btn => {
      btn.classList.toggle('active', Number(btn.dataset.siRisk) === Number(st.risk_pct_per_trade));
    });
    document.querySelectorAll('[data-si-maxopen]').forEach(btn => {
      btn.classList.toggle('active', Number(btn.dataset.siMaxopen) === Number(st.max_open_trades));
    });
  };

  window.executeSaveShadowIncomeConfig = async function() {
    const saveBtn = document.getElementById('si-modal-save-btn');
    const origText = saveBtn ? saveBtn.textContent : 'Save Settings';
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = 'Saving...';
    }
    try {
      const uid = window.currentUserId || 7;
      const st = window.__shadowIncomeModalState;
      const bnkInp = document.getElementById('si-modal-bankroll-input');
      const tgtInp = document.getElementById('si-modal-target-input');
      const stkInp = document.getElementById('si-modal-stake-input');
      const rskInp = document.getElementById('si-modal-risk-input');
      const wkdInp = document.getElementById('si-modal-weekday-input');
      const wkeInp = document.getElementById('si-modal-weekend-input');
      const lockChk = document.getElementById('si-modal-autolock');

      const bnkVal = Math.max(0.5, parseFloat(bnkInp?.value || st.bankroll) || 2.50);
      const tgtVal = Math.max(10, parseFloat(tgtInp?.value || st.daily_wage_target) || 100);
      const stkVal = Math.max(0.5, parseFloat(stkInp?.value || st.harvest_stake_size) || 2.50);
      const rskVal = Math.max(1, Math.min(100, parseFloat(rskInp?.value || st.risk_pct_per_trade) || 5));
      const maxOpen = Math.max(1, Math.min(10, parseInt(st.max_open_trades, 10) || 4));
      const wkdVal = Math.max(1, Math.min(30, parseInt(wkdInp?.value || st.weekday_target_trades, 10) || 5));
      const wkeVal = Math.max(1, Math.min(30, parseInt(wkeInp?.value || st.weekend_target_trades, 10) || 8));

      const payload = {
        user_id: uid,
        bankroll: bnkVal,
        current_bankroll: bnkVal,
        starting_bankroll: bnkVal,
        stage_mode: st.stage_mode || 'AUTO',
        daily_wage_target: tgtVal,
        harvest_stake_size: stkVal,
        risk_pct_per_trade: rskVal,
        max_open_trades: maxOpen,
        weekday_target_trades: wkdVal,
        weekend_target_trades: wkeVal,
        auto_lock_on_target: lockChk && lockChk.checked ? 1 : 0
      };

      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/config?user_id=${uid}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      closeShadowIncomeCustomizerModal();
      if (typeof showToast === 'function') {
        showToast('Daily Singles settings updated', 'success');
      }
      if (typeof loadShadowIncomeData === 'function') {
        await loadShadowIncomeData(true);
      }
    } catch (err) {
      console.error('[ShadowIncome] Save config error:', err);
      if (typeof showToast === 'function') {
        showToast('Failed to save Daily Singles settings', 'error');
      }
    } finally {
      if (saveBtn) {
        saveBtn.disabled = false;
        saveBtn.textContent = origText;
      }
    }
  };

  window.executeShadowIncomePick = async function(rank) {
    try {
      const uid = window.currentUserId || 7;
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/execute?user_id=${uid}&rank_num=${rank}`, {
        method: 'POST'
      });
      if (res.ok) {
        loadShadowIncomeData();
      }
    } catch(e) {
      console.error('[ShadowIncome] Execute error:', e);
    }
  };

  window.executeAllShadowIncome = async function() {
    try {
      const uid = window.currentUserId || 7;
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/execute?user_id=${uid}&deploy_all=true`, {
        method: 'POST'
      });
      if (res.ok) {
        loadShadowIncomeData();
      }
    } catch(e) {
      console.error('[ShadowIncome] Execute all error:', e);
    }
  };

  window.loadShadowIncomeData = async function() {
    try {
      const uid = window.currentUserId || 7;
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/daily?user_id=${uid}&t=` + Date.now());
      if (res.ok) {
        const data = await res.json();
        window.__shadowIncomeData = data;
        try { localStorage.setItem('shadow_income_cache', JSON.stringify(data)); } catch(_) {}
        // Guard against overwriting the screen if the user switched to Parlay Ladder
        if (window.__currentLadderType === 'SHADOW_INCOME' || window.__currentLadderType === 'DAILY_SINGLES') {
          renderShadowIncomeBoard(data);
        }
        if (typeof window.updateSportsNavStatus === 'function') {
          window.updateSportsNavStatus();
        }
      }
    } catch(e) {
      console.error('[ShadowIncome] Load error:', e);
    }
  };
window.__singlesModalState = {
    sizing_mode: 'PERCENT',
    risk_pct_per_trade: 2.5,
    fixed_trade_size: 15.0,
    max_daily_trades: 5,
    min_confidence: 70.0,
    min_edge: 2.5,
    is_enabled: false
  };
  window.openSinglesCustomizerModal = function() {
    const modal = document.getElementById('singles-customizer-modal');
    if (!modal) return;
    const sData = window.__singlesData || {};
    const cfg = sData.config || {};
    window.__singlesModalState.sizing_mode = String(cfg.sizing_mode || sData.sizing_mode || 'PERCENT').toUpperCase();
    window.__singlesModalState.risk_pct_per_trade = Number(cfg.risk_pct_per_trade || sData.risk_pct || 2.5);
    window.__singlesModalState.fixed_trade_size = Number(cfg.fixed_trade_size || sData.fixed_trade_size || 15.0);
    window.__singlesModalState.max_daily_trades = Number(cfg.max_daily_trades || sData.max_daily_trades || 5);
    window.__singlesModalState.min_confidence = Number(cfg.min_confidence || sData.min_confidence || 70.0);
    window.__singlesModalState.min_edge = Number(cfg.min_edge || sData.min_edge || 2.5);
    window.__singlesModalState.is_enabled = Boolean(sData.is_enabled !== undefined ? sData.is_enabled : cfg.is_enabled);
    syncSinglesModalVisuals();
    modal.classList.add('open');
    document.body.style.overflow = 'hidden';
  };
  window.closeSinglesCustomizerModal = function() {
    const modal = document.getElementById('singles-customizer-modal');
    if (modal) modal.classList.remove('open');
    document.body.style.overflow = '';
  };
  window.setSinglesModalSizingMode = function(mode) {
    window.__singlesModalState.sizing_mode = mode;
    syncSinglesModalVisuals();
  };
  window.setSinglesModalRiskPct = function(pct) {
    window.__singlesModalState.risk_pct_per_trade = pct;
    const inp = document.getElementById('singles-modal-risk-input');
    if (inp) inp.value = pct;
    syncSinglesModalVisuals();
  };
  window.onSinglesModalRiskInput = function(val) {
    const v = parseFloat(val);
    if (!isNaN(v) && v >= 0.5 && v <= 25.0) {
      window.__singlesModalState.risk_pct_per_trade = v;
      updateSinglesModalPreview();
    }
  };
  window.setSinglesModalFixedAmt = function(amt) {
    window.__singlesModalState.fixed_trade_size = amt;
    const inp = document.getElementById('singles-modal-fixed-input');
    if (inp) inp.value = amt;
    syncSinglesModalVisuals();
  };
  window.onSinglesModalFixedInput = function(val) {
    const v = parseFloat(val);
    if (!isNaN(v) && v >= 1.0 && v <= 500.0) {
      window.__singlesModalState.fixed_trade_size = v;
      updateSinglesModalPreview();
    }
  };
  window.setSinglesModalMaxTrades = function(n) {
    window.__singlesModalState.max_daily_trades = n;
    const btns = document.querySelectorAll('#singles-trades-presets .lgb-modal-preset-btn');
    btns.forEach(b => {
      const val = parseInt(b.textContent.trim());
      b.classList.toggle('active', val === n);
    });
    updateSinglesModalPreview();
  };
  window.setSinglesModalConf = function(conf, el) {
    window.__singlesModalState.min_confidence = conf;
    if (el && el.parentElement) {
      el.parentElement.querySelectorAll('.lgb-modal-chip').forEach(c => c.classList.remove('active'));
      el.classList.add('active');
    }
  };
  window.toggleSinglesModalAutoCard = function() {
    window.__singlesModalState.is_enabled = !window.__singlesModalState.is_enabled;
    const card = document.getElementById('singles-opt-auto-card');
    const badge = document.getElementById('singles-opt-auto-status');
    const en = window.__singlesModalState.is_enabled;
    if (card) card.classList.toggle('active', en);
    if (badge) {
      badge.textContent = en ? 'ACTIVE' : 'OFF';
      badge.className = `lgb-chip ${en ? 'sp' : ''}`;
    }
  };
  function updateSinglesModalPreview() {
    const st = window.__singlesModalState;
    const sData = window.__singlesData || {};
    const bankroll = Number(sData.current_bankroll || 652.03);
    let stake = 15.0;
    if (st.sizing_mode === 'FIXED') {
      stake = Math.max(1.0, Math.min(500.0, st.fixed_trade_size));
      const lbl = document.getElementById('singles-forecast-label');
      if (lbl) lbl.textContent = 'Fixed Flat Wager';
    } else {
      const pct = Math.max(0.5, Math.min(25.0, st.risk_pct_per_trade));
      stake = Math.max(1.0, Math.round(bankroll * (pct / 100.0) * 100) / 100);
      const lbl = document.getElementById('singles-forecast-label');
      if (lbl) lbl.textContent = `Auto-Scaled (${pct}% of $${bankroll.toFixed(2)})`;
    }
    const maxTrades = st.max_daily_trades || 5;
    const totalCap = stake * maxTrades;
    const stakeEl = document.getElementById('singles-modal-stake-preview');
    const capEl = document.getElementById('singles-modal-daily-cap');
    if (stakeEl) stakeEl.textContent = `$${stake.toFixed(2)}`;
    if (capEl) capEl.textContent = `$${totalCap.toFixed(2)}`;
  }
  function syncSinglesModalVisuals() {
    const st = window.__singlesModalState;
    const isFixed = (st.sizing_mode === 'FIXED');
    const tabPct = document.getElementById('singles-tab-pct');
    const tabFixed = document.getElementById('singles-tab-fixed');
    const badge = document.getElementById('singles-modal-mode-badge');
    const secPct = document.getElementById('singles-sec-pct');
    const secFixed = document.getElementById('singles-sec-fixed');
    if (tabPct) tabPct.className = !isFixed ? 'on s' : '';
    if (tabFixed) tabFixed.className = isFixed ? 'on s' : '';
    if (badge) badge.textContent = isFixed ? 'FIXED $' : 'DYNAMIC %';
    if (secPct) secPct.style.display = isFixed ? 'none' : '';
    if (secFixed) secFixed.style.display = isFixed ? '' : 'none';
    // Preset buttons highlight
    const riskBtns = document.querySelectorAll('#singles-sec-pct .lgb-modal-preset-btn');
    riskBtns.forEach(b => {
      const v = parseFloat(b.textContent);
      b.classList.toggle('active', Math.abs(v - st.risk_pct_per_trade) < 0.05);
    });
    const fixedBtns = document.querySelectorAll('#singles-sec-fixed .lgb-modal-preset-btn');
    fixedBtns.forEach(b => {
      const v = parseFloat(b.textContent.replace('$', ''));
      b.classList.toggle('active', Math.abs(v - st.fixed_trade_size) < 0.05);
    });
    const riskInp = document.getElementById('singles-modal-risk-input');
    if (riskInp) riskInp.value = st.risk_pct_per_trade;
    const fixedInp = document.getElementById('singles-modal-fixed-input');
    if (fixedInp) fixedInp.value = st.fixed_trade_size;
    const card = document.getElementById('singles-opt-auto-card');
    const autoBadge = document.getElementById('singles-opt-auto-status');
    if (card) card.classList.toggle('active', st.is_enabled);
    if (autoBadge) {
      autoBadge.textContent = st.is_enabled ? 'ACTIVE' : 'OFF';
      autoBadge.className = `lgb-chip ${st.is_enabled ? 'sp' : ''}`;
    }
    // Set Max Trades buttons
    const tradeBtns = document.querySelectorAll('#singles-trades-presets .lgb-modal-preset-btn');
    tradeBtns.forEach(b => {
      const v = parseInt(b.textContent.trim());
      b.classList.toggle('active', v === st.max_daily_trades);
    });
    updateSinglesModalPreview();
  }
  window.executeSaveSinglesConfig = async function() {
    const saveBtn = document.getElementById('singles-modal-save-btn');
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = 'Saving…';
    }
    try {
      const uid = window.currentUserId || 7;
      const st = window.__singlesModalState;
      const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
      const payload = {
        user_id: uid,
        sizing_mode: st.sizing_mode,
        risk_pct_per_trade: st.risk_pct_per_trade,
        fixed_trade_size: st.fixed_trade_size,
        max_daily_trades: st.max_daily_trades,
        min_confidence: st.min_confidence,
        min_edge: st.min_edge,
        is_enabled: st.is_enabled ? 1 : 0
      };
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/singles/config`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { 'Authorization': `Bearer ${token}` } : {})
        },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        closeSinglesCustomizerModal();
        loadSportsLadder(true);
      } else {
        alert('Failed to save settings. Please try again.');
      }
    } catch (e) {
      console.error('[Singles] Save config error:', e);
      alert('Error saving settings: ' + e.message);
    } finally {
      if (saveBtn) {
        saveBtn.disabled = false;
        saveBtn.textContent = 'Save Settings';
      }
    }
  };
  const renderBoxedLegCard = (l, h, opts) => {
    const suitPrefix = (opts && opts.suit) ? `<span class="lgb-don-suit">${opts.suit}</span>` : '';
    const side=(l.side||'YES').toUpperCase();
    const livePrice=l.live_price!==undefined ? Number(l.live_price) : Number(l.price||0.75);
    let liveOdds=l.live_odds_pct!==undefined ? l.live_odds_pct : (l.odds_pct||Math.round(Number(l.price||0.75)*100));
    if(side==='NO' && liveOdds<40 && (Number(l.price||0)>=0.70 || Number(l.odds_pct||0)>=70)){
      liveOdds=100-liveOdds;
    }
    const histRaw = (l.historical_hit_rate != null && Number(l.historical_hit_rate) > 0) ? l.historical_hit_rate : ((l.l10_hit_rate != null && Number(l.l10_hit_rate) > 0) ? l.l10_hit_rate : l.h2h_hit_rate);
    const hist = histRaw ? Math.round(Number(histRaw)) : null;
    const isLive=Boolean(l.is_live);
    const isFinal=Boolean(l.is_final);
    const pickText = (typeof lgbLegPickText === 'function') ? lgbLegPickText(l) : (l.line || l.team || 'Pick');
    const cleanPick = String(pickText || '').trim();
    const meta = lgbResolveMatchupMeta(l);
    const logoImg = (url) => url ? `<img class="lgb-tlogo" src="${url}" alt="" loading="lazy" onerror="this.style.display='none'">` : '';
    const matchupHtml = (meta.awayName && meta.homeName && meta.awayName !== 'Team')
      ? `${logoImg(meta.awayLogo)}<span class="lgb-tname">${esc(meta.awayName)}</span><span class="lgb-at-sep">@</span>${logoImg(meta.homeLogo)}<span class="lgb-tname">${esc(meta.homeName)}</span>`
      : `<span style="font-size:12px;line-height:1;flex-shrink:0">${ic(l.sport)}</span><span class="lgb-tname">${esc(meta.fallbackTitle)}</span>`;

    const stDate = okDate(l.start_time);
    const isStarted = stDate && (Date.now() >= stDate.getTime());
    const cardStateCls = h ? 'won' : ((isLive || isStarted) ? 'live' : '');
    const isFloorHit = Boolean(l.floor_hit || (h && isLive));
    const rawKick = l.kickoff_display ? String(l.kickoff_display).trim() : '';
    const kickTimeOnly = rawKick.replace(/^(?:PRE\s+)?\d{1,2}\/\d{1,2}\s*[-·]\s*/i, '').replace(/\s*(?:EST|EDT|ET)$/i, '').trim();
    const hasRealKick = kickTimeOnly && !/^(?:pre\s+)?(scheduled|tbd|today|pending)$/i.test(kickTimeOnly);
    const fmtStart = stDate ? stDate.toLocaleTimeString(undefined, {hour:'numeric', minute:'2-digit'}) : '';
    const shortClock = isFloorHit
      ? `<span class="lgb-mini-tag won" style="background:rgba(16,185,129,0.2);color:#34d399;border:1px solid rgba(16,185,129,0.4)">✓ HIT</span>`
      : (isFinal
        ? `<span class="lgb-mini-tag ${h ? 'live' : 'fin'}">${h ? '✓ WON' : 'FINAL'}</span>`
        : (isLive || isStarted
          ? `<span class="lgb-mini-tag live">● ${l.live_score ? esc(l.live_score) : 'LIVE'}${l.live_clock ? ' · ' + esc(l.live_clock) : ''}</span>`
          : `<span class="lgb-time-pill">${esc(hasRealKick ? kickTimeOnly : (fmtStart || 'Today'))}</span>`));

    const fairPct = l.fair_prob ? Math.round(Number(l.fair_prob) * (Number(l.fair_prob) <= 1 ? 100 : 1)) : (hist ? Math.round(Number(hist)) : null);
    const evDiff = (fairPct !== null && liveOdds > 0) ? (fairPct - liveOdds) : null;
    const oddsColor = liveOdds >= 90 ? '#34d399' : (liveOdds >= 80 ? '#fbbf24' : '#f87171');
    const entryVal = Number(l.price || livePrice || 0);
    const entryStr = entryVal > 0 ? `$${entryVal.toFixed(2)}` : '';

    let r3Left = '', r3Right = '', r3RightColor = '#64748b', r3IsLive = false, progPct = null, progColor = '#38bdf8';
    if (l.live_stat_note) {
      const parts = String(l.live_stat_note).split(' • ');
      r3Left = `📊 ${parts[0] || ''}`;
      r3Right = parts.slice(1).join(' • ');
      const isLost = /LOST|Trailing/i.test(r3Right);
      const isHitStat = /HIT|WON|COVER|LEADING/i.test(r3Right);
      r3RightColor = isLost ? '#f87171' : (isHitStat ? '#34d399' : '#67e8f9');
      r3IsLive = true;
      if (l.live_stat_progress !== null && l.live_stat_progress !== undefined) {
        progPct = Math.max(0, Math.min(100, Number(l.live_stat_progress)));
        progColor = isLost ? '#ef4444' : (isHitStat ? '#10b981' : '#38bdf8');
      }
    } else if (isFinal) {
      r3Left = h ? '✓ Leg hit · Final' : 'Final · Settled';
      r3Right = entryStr ? `Entry ${entryStr}` : 'FINAL';
      r3RightColor = h ? '#34d399' : '#94a3b8';
      r3IsLive = h;
    } else if (isLive || isStarted) {
      r3Left = h ? '✓ Target reached · Settling' : '● In play · Tracking live feed';
      r3Right = entryStr ? `Entry ${entryStr}` : 'LIVE';
      r3RightColor = h ? '#34d399' : '#67e8f9';
      r3IsLive = true;
    } else {
      const hNote = String(l.history_note || l.l10_summary || '').trim();
      r3Left = hNote ? hNote : (hist ? `✓ ${hist}% verified hit rate` : 'Pre-game · Scheduled');
      r3Right = entryStr ? `Entry ${entryStr}` : 'PRE';
    }

    return `<div class="lgb-boxed-card ${side === 'NO' ? 'side-no' : ''} ${cardStateCls}">
      <div class="lgb-boxed-r1">
        <div class="lgb-matchup-flex">${suitPrefix}${matchupHtml}</div>
        <div style="display:flex;align-items:center;gap:5px;flex-shrink:0">
          <span class="lgb-pick-pill ${side === 'NO' ? 'no' : 'yes'}" style="font-size:8px;padding:1px 5px">${side}</span>
          <span class="tn" style="font-size:13px;font-weight:800;font-family:'IBM Plex Mono',ui-monospace,monospace;color:${oddsColor}">${h ? '✓ ' : ''}${liveOdds}%</span>
        </div>
      </div>
      <div class="lgb-boxed-r2">
        <div class="lgb-prop-txt">${esc(cleanPick)}</div>
        <div class="lgb-meta-right">
          ${hist ? `<span class="lgb-hit-pill">⚡${hist}%</span>` : ''}
          ${(evDiff !== null && evDiff >= 3) ? `<span class="lgb-ev-pill" title="Empirical ${fairPct}% vs ${liveOdds}¢">+${evDiff}%</span>` : ''}
          ${shortClock}
        </div>
      </div>
      <div class="lgb-boxed-r3">
        <span class="lgb-r3-left ${r3IsLive ? 'live' : ''}">${esc(r3Left)}</span>
        ${r3Right ? `<span class="lgb-r3-right" style="color:${r3RightColor}">${esc(r3Right)}</span>` : ''}
      </div>
      ${(!r3IsLive && (l.why || l.thesis || l.research_note)) ? `<div style="font-size:10px;color:#94a3b8;line-height:1.38;margin-top:4px;white-space:normal;word-break:break-word">${esc(String(l.why || l.thesis || l.research_note || '').trim())}</div>` : ''}
      ${progPct !== null ? `<div class="lgb-card-prog"><i style="width:${progPct}%;background:${progColor}"></i></div>` : ''}
    </div>`;
  };

  window.toggleR90AllLevelsView = function(showAll) {
    window.__r90AllLevelsView = Boolean(showAll);
    const activeData = typeof window.getActiveLadderData === 'function'
      ? window.getActiveLadderData()
      : (window.__currentLadderType === 'COMPOUNDER_100' ? window.__rollover90Data : window.__ladderData);
    if (activeData && typeof window.renderLadderGameBoard === 'function') {
      window.renderLadderGameBoard(activeData);
    }
    try {
      const spList = document.getElementById('sports-event-list');
      if (spList) spList.scrollTop = 0;
      window.scrollTo(0, 0);
    } catch (_) {}
  };

  window.syncLgbViewportFit = function() {
    const topEl = document.getElementById('lgb-top');
    const lgbEl = topEl && topEl.querySelector('.lgb');
    if (!lgbEl) return;
    if (lgbEl.classList.contains('r90-all-page')) {
      lgbEl.style.removeProperty('min-height');
      lgbEl.style.removeProperty('height');
      lgbEl.style.removeProperty('max-height');
      return;
    }
    const isDon = lgbEl.classList.contains('don');
    const isExactFit = isDon || (lgbEl.classList.contains('r90') && !lgbEl.classList.contains('r90-all-page'));
    const tabEl = document.getElementById('recent-executions-panel');
    const spList = document.getElementById('sports-event-list');
    const isDesktopList = Boolean(spList && window.innerWidth >= 1024 && spList.clientHeight >= 360);

    let avail = 0;
    if (isDesktopList) {
      avail = Math.floor(spList.clientHeight - 4);
    } else {
      const lgbRectTop = lgbEl.getBoundingClientRect().top;
      if (lgbRectTop < 20) return;
      const docTop = lgbRectTop + window.scrollY;
      const tabTop = (tabEl && tabEl.classList.contains('collapsed'))
        ? tabEl.getBoundingClientRect().top
        : (window.innerHeight - 54);
      avail = Math.floor(tabTop - docTop) - (isExactFit ? 2 : 0);
    }

    if (avail >= 360 && avail <= window.innerHeight) {
      const prevH = parseInt(lgbEl.style.height || '0', 10);
      if (isExactFit && Math.abs(prevH - avail) <= 1 && lgbEl.style.maxHeight === (avail + 'px')) return;
      lgbEl.style.minHeight = avail + 'px';
      if (isExactFit) {
        lgbEl.style.height = avail + 'px';
        lgbEl.style.maxHeight = avail + 'px';
      } else {
        lgbEl.style.removeProperty('height');
        lgbEl.style.removeProperty('max-height');
      }
    }
  };

  window.renderLadderGameBoard=function(data){
    // Dec 15: the Recent Trades bottom sheet opens expanded and covers the ladder legs / Deploy button.
    // Collapse it once per page load the first time a ladder board renders (the user can still open it).
    try {
      if (!window.__lgbSheetAutoCollapsed && data && data.challenge) {
        window.__lgbSheetAutoCollapsed = true;
        const _repPanel = document.getElementById('recent-executions-panel');
        if (_repPanel && !_repPanel.classList.contains('collapsed') && typeof window.toggleRecentExecutionsDrawer === 'function') {
          window.toggleRecentExecutionsDrawer();
        }
      }
    } catch (_) {}
    const top=document.getElementById('lgb-top'),bot=document.getElementById('lgb-bottom');
    if(!top||!bot||!data||!data.challenge)return;
    const chal=data.challenge;
    const lt=chal.ladder_type||window.__currentLadderType||'STANDARD';
    if (lt === 'COMPOUNDER_100') {
      window.__rollover90Data = data;
    } else if (lt === 'STANDARD') {
      window.__ladderData = data;
    }
    const normLt=(lt==='DAILY_SINGLES'||lt==='SPEEDRUN_3H')?'SHADOW_INCOME':String(lt||'STANDARD').toUpperCase();
    if(typeof window.isLadderTabVisible==='function'&&!window.isLadderTabVisible(normLt)){
      const fb=typeof window.getFirstVisibleLadderTab==='function'?window.getFirstVisibleLadderTab():null;
      if(fb&&fb!==normLt&&typeof window.switchLadderType==='function'){
        window.switchLadderType(fb);
      }else if(typeof window.applySportsLadderTabVisibility==='function'){
        window.applySportsLadderTabVisibility();
      }
      return;
    }
    const spd=lt==='SPEEDRUN_3H';
    const road=(data.roadmap||[]);
    const cur=data.current_step_number||chal.current_step||1;
    const maxSteps=road.length||10;
    const step=data.current_step||road.find(s=>s.step_number===cur)||road[0]||{legs:[]};
    const legs=step.legs||[];
    const lgbSig = JSON.stringify([lt, cur, maxSteps, Boolean(window.__r90AllLevelsView), Boolean(window.__lgbAllOpen), chal.status, chal.is_enabled, chal.auto_rollover, chal.starting_stake, chal.current_bankroll, chal.vault_balance, chal.vault_skim_pct, step.status, step.wager, step.potential_payout, step.projected_payout, step.live_chance_pct, legs.map(l=>[l.ticker,l.side,l.price,l.live_price,l.is_hit,l.floor_hit,l.game_status,l.clock]), road.map(s=>[s.step_number,s.status,s.wager,s.projected_payout,(s.legs||[]).length])]);
    if (top.querySelector('.lgb:not(.don):not(.shadow-income)') && window.__lgbRenderSig === lgbSig) {
      if (typeof window.syncLgbViewportFit === 'function') window.syncLgbViewportFit();
      return;
    }
    window.__lgbRenderSig = lgbSig;
    window.__donRenderSig = null;
    const prob=legs.reduce((a,l)=>a*Number(l.price||1),1);
    const enabled=(chal.is_enabled!==undefined?Boolean(chal.is_enabled):chal.status==='ACTIVE');
    const auto=Boolean(chal.auto_rollover);
    const finalStepNum = maxSteps; const sFinal = road.find(s=>s.step_number===finalStepNum) || road.at(-1) || {}; const target=Number(sFinal.projected_payout || sFinal.potential_payout || chal.target_payout || 0);
    const stState=s=>{const st=String(s.status||'').toUpperCase();if(st.includes('WIN')||st.includes('WON'))return 'd';if(st.includes('LOSS')||st.includes('LOST')||st.includes('FAIL'))return 'l';return s.step_number===cur?'c':'';};
    const mx=Math.max(1,...road.map(s=>Number(s.projected_payout||0)));
    const isStepExecuted = (String(step.status) === 'ACTIVE' && Boolean(step.executed_order_id));
    const wager = isStepExecuted
      ? Number(step.wager || chal.current_bankroll || chal.starting_stake || 0)
      : Number(chal.current_bankroll || step.wager || chal.starting_stake || 0);
    const payout = Number(step.projected_payout || step.potential_payout || wager);
    let status='';
    if(chal.status==='COMPLETED')status='<span class="lgb-badge won">🏆 Ladder complete</span>';
    else if(chal.status==='FAILED')status='<span class="lgb-badge lost">Ladder busted</span>';
    else if(lt==='COMPOUNDER_100')status='';
    else status=`<span class="lgb-chip">${spd?'⚡ Speedrun (Single Leg)':'🛡️ Standard'}</span>`;

    let actionBtn;
    if(chal.status==='COMPLETED'||chal.status==='FAILED') {
      actionBtn=`<button type="button" class="lgb-ctrl-btn act" onclick="resetLadderChallengePrompt()">↺ <span>New Ladder</span></button>`;
    } else if(!enabled) {
      actionBtn=`<button type="button" class="lgb-ctrl-btn act paused" onclick="toggleLadderEnabledState()">⏸ <span>Enable</span></button>`;
    } else if(String(step.status)==='ACTIVE' && Boolean(step.executed_order_id)) {
      actionBtn=`<button type="button" class="lgb-ctrl-btn act live" disabled>● <span>In Play</span></button>`;
    } else if(auto) {
      actionBtn=`<button type="button" class="lgb-ctrl-btn act on btn-sheen" onclick="deployCurrentLadderStep(${cur})">⚡ <span>Deploy L${cur}</span></button>`;
    } else {
      actionBtn=`<button type="button" class="lgb-ctrl-btn act btn-sheen" onclick="deployCurrentLadderStep(${cur})">▶ <span>Play L${cur}</span></button>`;
    }

    const visCount = typeof window.getVisibleLadderTabsCount === 'function' ? window.getVisibleLadderTabsCount() : 4;
    const hideStd = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('STANDARD');
    const hideShd = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('SHADOW_INCOME');
    const hideR90 = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('COMPOUNDER_100');
    const hideDon = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('DOUBLE_OR_NOTHING');
    const isR90 = (lt === 'COMPOUNDER_100');
    const isStd = (lt === 'STANDARD');
    const isAllPage = (isR90 || isStd) && Boolean(window.__r90AllLevelsView);
    const rawRoad = (road && road.length) ? [...road] : [];
    const targetTotalSteps = Number(data.total_steps || (data.custom_config && data.custom_config.target_steps) || rawRoad.length || 10);
    const defaultCombOdds = isR90 ? 0.58 : 0.48;
    const defaultRoiMult = isR90 ? 0.65 : 1.00;
    let runningWager = Number(chal.current_bankroll || chal.starting_stake || (rawRoad[0] && rawRoad[0].wager) || 10);
    for (let i = 0; i < rawRoad.length; i++) {
      const stObj = rawRoad[i];
      const stLs = stObj.legs || [];
      const stIsPh = Boolean(stObj.is_placeholder || (stLs.length > 0 && stLs.every(l => l && (l.placeholder || String(l.ticker || '').toUpperCase().startsWith('PLACEHOLDER-')))));
      const stStatus = String(stObj.status || '').toUpperCase();
      if (stStatus === 'WON' || stStatus === 'SETTLED_WIN' || stStatus === 'WON_STEP' || stStatus === 'LOST' || stStatus === 'SETTLED_LOSS' || stStatus === 'ACTIVE' || stStatus === 'IN_PLAY') {
        runningWager = Number(stObj.projected_payout || stObj.potential_payout || stObj.wager || runningWager);
        continue;
      }
      const prevW = Number(stObj.wager || 0);
      const prevPay = Number(stObj.projected_payout || stObj.potential_payout || 0);
      const hasBackendNet = (isR90 && prevPay > prevW && prevW > 0) || (!stIsPh && prevPay > prevW && Math.abs(prevW - runningWager) < 0.02);
      if (!(isR90 && hasBackendNet)) {
        stObj.wager = Math.round(runningWager * 100) / 100;
      }
      if (hasBackendNet) {
        stObj.potential_payout = Math.round(prevPay * 100) / 100;
        stObj.projected_payout = stObj.potential_payout;
      } else if (!stIsPh && stLs.length > 0 && (stObj.combined_odds || stObj.combined_price) && Number(stObj.combined_odds || stObj.combined_price) > 0 && Number(stObj.combined_odds || stObj.combined_price) < 1) {
        const cOdds = Number(stObj.combined_odds || stObj.combined_price);
        const netMult = Math.max(0.05, ((1 / cOdds) - 1) * 0.95);
        stObj.potential_payout = Math.round(stObj.wager * (1 + netMult) * 100) / 100;
        stObj.projected_payout = stObj.potential_payout;
        stObj.profit_pct = Math.round(netMult * 100);
      } else {
        stObj.potential_payout = Math.round(stObj.wager * (1 + defaultRoiMult) * 100) / 100;
        stObj.projected_payout = stObj.potential_payout;
        stObj.profit_pct = Math.round(defaultRoiMult * 100);
      }
      runningWager = stObj.projected_payout;
    }
    let lastPayout = runningWager;
    for (let sn = rawRoad.length + 1; sn <= targetTotalSteps; sn++) {
      const estWager = Math.round(lastPayout * 100) / 100;
      const estPayout = Math.round(estWager * (1 + defaultRoiMult) * 100) / 100;
      rawRoad.push({
        step_number: sn,
        status: 'UNSTAGED',
        legs: [],
        combined_odds: defaultCombOdds,
        profit_pct: Math.round(defaultRoiMult * 100),
        wager: estWager,
        potential_payout: estPayout,
        is_placeholder: true,
      });
      lastPayout = estPayout;
    }
    const allRoad = rawRoad;
    const segBarHtml = `
      <div class="lgb-seg ${visCount <= 1 ? 'lgb-hidden' : ''}" id="lgb-main-tab-seg" data-vis-count="${visCount}">
        <button type="button" data-ladder-tab="STANDARD" class="${lt==='STANDARD'?'on s':''} ${hideStd?'lgb-hidden':''}" onclick="switchLadderType('STANDARD')">🛡️ Core Ladder <small>10-Step</small></button>
        <button type="button" data-ladder-tab="SHADOW_INCOME" class="${lt==='SHADOW_INCOME'?'on f':''} ${hideShd?'lgb-hidden':''}" onclick="switchLadderType('SHADOW_INCOME')">⚡ Daily Singles <small>Straight Bets</small></button>
        <button type="button" data-ladder-tab="COMPOUNDER_100" class="${lt==='COMPOUNDER_100'?'on r':''} ${hideR90?'lgb-hidden':''}" onclick="switchLadderType('COMPOUNDER_100')">🔥 Compounder <small>15-Step · 100%+</small></button>
        <button type="button" data-ladder-tab="DOUBLE_OR_NOTHING" class="${lt==='DOUBLE_OR_NOTHING'?'on d':''} ${hideDon?'lgb-hidden':''}" onclick="switchLadderType('DOUBLE_OR_NOTHING')">💎 Double or Nothing <small>6-Leg · 2×</small></button>
      </div>`;
    const actionsRowHtml = `
      <div class="lgb-actions-row">
        ${actionBtn}
        <button type="button" class="lgb-ctrl-btn ${enabled?'on':'off'}" onclick="toggleLadderEnabledState()">
          <i></i><span>Ladder ${enabled?'ON':'OFF'}</span>
        </button>
        ${(isStd || isR90) ? '' : `<button type="button" class="lgb-ctrl-btn ${auto?'on':'off'}" onclick="toggleLadderAutoRollover()">
          <i></i><span>Auto-Roll ${auto?'ON':'OFF'}</span>
        </button>`}
      </div>`;

    if (isAllPage) {
      const allAcc = isStd ? '#a78bfa' : '#38bdf8';
      const allGlow = isStd ? 'rgba(139,92,246,0.4)' : 'rgba(56,189,248,0.4)';
      top.innerHTML = `<div class="lgb ${isR90?'r90':'std'} r90-all-page">
        ${segBarHtml}
        <div class="lgb-all-page-hdr">
          <button type="button" class="lgb-back-btn" onclick="toggleR90AllLevelsView(false)">← Back</button>
          <div style="display:flex;align-items:center;gap:8px;min-width:0">
            <span class="lgb-lbl" style="font-size:11px;letter-spacing:0.14em;font-weight:900;color:${allAcc};text-shadow:0 0 10px ${allGlow}">ALL LEVELS</span>
            <span style="font-size:9.5px;color:#94a3b8;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.08);padding:2px 7px;border-radius:999px;font-weight:800">${allRoad.length} Steps</span>
          </div>
          <button type="button" class="lgb-action-pill" style="font-size:10.5px;padding:4px 10px;border-radius:9px" onclick="lgbToggleAllRows()">
            <span id="lgb-toggle-all-text">${window.__lgbAllOpen ? '▾ Collapse All' : '▸ Expand All'}</span>
          </button>
        </div>
      </div>`;
    } else {
      top.innerHTML=`<div class="lgb ${spd?'spd':''} ${isR90?'r90':(lt==='STANDARD'?'std':'')}">
        ${segBarHtml}

      <div class="lgb-card lgb-hud">

        <div class="lgb-row lgb-between">

          <span class="lgb-lvl" style="white-space:nowrap">LEVEL ${cur} / ${maxSteps}</span>

          <div class="lgb-hud-actions">

            ${status}

            ${(() => {
              const vBal = Number(chal.vault_balance || 0);
              const vSkim = chal.vault_skim_pct !== undefined && chal.vault_skim_pct !== null ? Number(chal.vault_skim_pct) : 15;
              const vStart = Number(chal.vault_start_step || 3);
              const vOn = vSkim > 0;
              return `<button type="button" class="lgb-action-pill" onclick="cycleLadderVaultSkim('${lt}', ${vSkim}, ${vStart})" title="Profit Vault Ratchet: skims ${vSkim}% of net profit on wins from Step ${vStart}+ into locked profit. Click to cycle OFF / 15% / 20% / 25%." style="color:${vOn?'#6ee7b7':'#94a3b8'};">🔒 ${$2(vBal)} · ${vOn ? `${Math.round(vSkim)}%` : 'OFF'}</button>`;
            })()}

            <button type="button" class="lgb-action-pill cfg" onclick="openLadderCustomizerModal('customize', '${lt}')">⚙️ Customize</button>

          </div>

        </div>

        <div class="lgb-flow">
          <div class="lgb-flow-left">
            <div class="lgb-flow-col">
              <span class="lgb-flow-lbl">Wager</span>
              <span class="lgb-flow-val wager tn">${$2(wager)}</span>
            </div>
            <div class="lgb-flow-arrow">
              <span class="lgb-flow-lbl" style="visibility:hidden">&nbsp;</span>
              <span class="lgb-flow-val arrow">→</span>
            </div>
            <div class="lgb-flow-col">
              <span class="lgb-flow-lbl">${String(step.status) === 'ACTIVE' ? 'Target Payout' : 'Potential Payout'}</span>
              <div style="display:flex;align-items:flex-start;gap:4px">
                <span class="lgb-flow-val payout tn" style="${String(step.status) === 'ACTIVE' ? (lt === 'STANDARD' ? 'color:#c4b5fd;text-shadow:0 0 16px rgba(139,92,246,0.55);' : 'color:#38bdf8;text-shadow:0 0 16px rgba(56,189,248,0.55);') : ''}">${$2(payout)}</span>
                ${(payout > wager && wager > 0) ? `<span class="lgb-profit-chip" style="font-size:9.5px;padding:1px 5px;margin-top:1px;line-height:1.15">+${Math.round(((payout - wager)/wager)*100)}%</span>` : ''}
              </div>
            </div>
          </div>
          <div class="lgb-flow-right">
            <span class="lgb-flow-lbl">Step ${finalStepNum} Est. Payout</span>
            <span class="lgb-flow-val target tn">${$2(target)}</span>
          </div>
        </div>

        <div class="lgb-ladder" style="grid-template-columns:repeat(${maxSteps},1fr);margin-bottom:10px">${road.map(s=>{const st=stState(s);const delay=!st?`animation-delay:${(s.step_number*0.12).toFixed(2)}s;`:'';return `<div class="${st}" title="Step ${s.step_number}: ${$0(s.wager)} → ${$0(s.projected_payout)}" style="height:${Math.round(28+((s.step_number-1)/Math.max(1,maxSteps-1))*72)}%;${delay}"><span>${s.step_number}</span></div>`;}).join('')}</div>

      </div>

      ${isR90 ? actionsRowHtml : ''}

      <div class="lgb-card lgb-mt" style="overflow:hidden">

        <div class="lgb-meter"><div style="flex:1"><div class="lgb-lbl">${spd || legs.length===1 ? "Chance leg hits" : "Chance all legs hit"} ${step.live_chance_pct ? `<span class="px-1.5 py-0.5 rounded text-[8px] font-mono font-bold uppercase tracking-wider bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 ml-1.5 animate-pulse">● LIVE ${step.live_chance_pct}%</span>` : ""}${isR90 && legs.length > 5 ? `<span style="margin-left:6px;padding:1px 6px;border-radius:999px;font-size:8.5px;font-family:monospace;font-weight:800;background:rgba(56,189,248,0.12);color:#7dd3fc;border:1px solid rgba(56,189,248,0.28)">${legs.length} LEGS · SCROLL ↕</span>` : ""}</div><div class="lgb-prob" style="margin-top:4px;height:5px"><i style="width:${step.live_chance_pct || Math.round(prob*100)}%"></i></div></div><span class="pc tn">${step.live_chance_pct || Math.round(prob*100)}%</span></div>

        ${(() => {
          const curIsPh = Boolean(step.is_placeholder || (legs.length > 0 && legs.every(l => l && (l.placeholder || String(l.ticker || '').toUpperCase().startsWith('PLACEHOLDER-')))));
          if (curIsPh) {
            const ph0 = legs[0] || {};
            const phTitle = step.placeholder_reason || (ph0.matchup ? `${ph0.matchup} · ${ph0.line || 'Awaiting legs'}` : 'Scheduled wave reserved — awaiting Kalshi legs');
            return `<div style="margin:10px 12px 12px;padding:12px 14px;border-radius:10px;background:rgba(245,158,11,0.08);border:1px dashed rgba(245,158,11,0.38);display:flex;flex-direction:column;gap:4px">
              <div style="font-size:11px;font-weight:900;color:#fcd34d;letter-spacing:0.04em;text-transform:uppercase">⏳ Step Placeholder · Awaiting Legs</div>
              <div style="font-size:11.5px;color:#cbd5e1">${esc(phTitle)}</div>
              <div style="font-size:10px;color:#94a3b8">Engine will auto-populate vetted legs as soon as Kalshi opens this slate.</div>
            </div>`;
          }
          if (lt === 'STANDARD' && legs.length > 0 && legs.length <= 2) {
            return `<div class="lgb-legs-wrap" style="padding:8px 10px 10px"><div style="display:flex;flex-direction:column;gap:8px">
              ${legs.map(l => {
                const hit = legHit(l);
                const side = String(l.side || 'YES').toUpperCase();
                const isYes = side === 'YES';
                const price = Number(l.price || 0);
                const pct = Math.round(price * 100);
                const meta = lgbResolveMatchupMeta(l);
                const teamL = meta.awayName || String(l.matchup || l.ticker || 'Matchup');
                const teamR = meta.homeName || '';
                const logoL = l.away_logo || l.team1_logo || meta.awayLogo || '';
                const logoR = l.home_logo || l.team2_logo || meta.homeLogo || '';
                const pickLabel = l.title || l.line || l.market_title || l.ticker || '';
                const histRaw = (l.historical_hit_rate != null && Number(l.historical_hit_rate) > 0)
                  ? l.historical_hit_rate
                  : ((l.l10_hit_rate != null && Number(l.l10_hit_rate) > 0) ? l.l10_hit_rate : l.h2h_hit_rate);
                const histPct = histRaw != null ? Math.round(Number(histRaw) <= 1 ? Number(histRaw) * 100 : Number(histRaw)) : null;
                const hNote = String(l.history_note || l.l10_note || l.l10_summary || '').trim();
                const resScore = (l.research_score != null && Number(l.research_score) > 0) ? Math.round(Number(l.research_score)) : null;
                const isLive = Boolean(l.is_live || l.live_status === 'LIVE');
                const isFinal = Boolean(l.is_final || l.live_status === 'FINAL');
                const liveScore = String(l.live_score || '').trim();
                const liveClock = String(l.live_clock || l.clock || l.game_status || '').trim();
                const liveStatNote = String(l.live_stat_note || l.live_stat || l.live_note || '').trim();
                const liveProg = (l.live_stat_progress != null) ? Math.max(0, Math.min(100, Number(l.live_stat_progress))) : ((l.progress_pct != null) ? Math.max(0, Math.min(100, Number(l.progress_pct))) : null);
                const livePx = (l.live_price != null && Number(l.live_price) > 0) ? Number(l.live_price) : price;
                const livePct = Math.round(livePx * 100);
                const confPct = (l.confidence != null && Number(l.confidence) > 0) ? Math.round(Number(l.confidence) <= 1 ? Number(l.confidence) * 100 : Number(l.confidence)) : null;
                const edgeVal = (l.edge_pct != null) ? Number(l.edge_pct) : (l.ev_pct != null ? Number(l.ev_pct) : null);
                const vettedNote = String(l.vetted_reason || l.rationale || l.sharp_note || l.vegas_note || l.injury_note || '').trim();
                const awayRec = String(l.away_record || l.team1_record || l.away_rec || '').trim();
                const homeRec = String(l.home_record || l.team2_record || l.home_rec || '').trim();
                const startDisp = l.start_time ? (() => { const d = okDate(l.start_time); return d ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : ''; })() : '';
                const borderCol = hit ? 'rgba(52,211,153,0.55)' : (isYes ? 'rgba(52,211,153,0.28)' : 'rgba(248,113,113,0.28)');
                const accentBar = hit ? '#34d399' : (isYes ? '#10b981' : '#f87171');
                const scoreParts = liveScore ? liveScore.split(/\s*[-:]\s*/) : [];
                const scoreL = scoreParts[0] !== undefined && scoreParts[0] !== '' ? scoreParts[0] : '';
                const scoreR = scoreParts[1] !== undefined && scoreParts[1] !== '' ? scoreParts[1] : '';
                const centerClock = isLive ? (liveClock || 'LIVE') : (isFinal ? 'FINAL' : (startDisp || 'VS'));
                const isPlayerProp = Boolean(l.player_name || String(l.market_type || '').toUpperCase() === 'PLAYER_PROP' || /PTS|AST|REB|3PT|NHLAST|NHLGOAL|PASSYDS|RUSHYDS|RECYDS|REC|ANYTD|SOG/i.test(String(l.ticker || '')));
                const _spL = String(l.sport || '').toLowerCase();
                const sportSlug = _spL.includes('nhl') ? 'nhl'
                  : (_spL.includes('nfl') ? 'nfl'
                  : (_spL.includes('mlb') ? 'mlb'
                  : (_spL.includes('wnba') ? 'wnba'
                  : (_spL.includes('ncaaf') ? 'college-football'
                  : (_spL.includes('ncaab') ? 'mens-college-basketball'
                  : (_spL.includes('soc') ? 'soccer'
                  : ((_spL.includes('ten') || _spL.includes('atp') || _spL.includes('wta')) ? 'tennis' : 'nba')))))));
                const espnPid = l.espn_player_id || l.player_id || '';
                const playerName = String(l.player_name || '').trim() || pickLabel.replace(/^(?:YES|NO)\s*·\s*/i, '').split(/:|\s+(?:Under|Over|U\d|O\d|\d+\+)/i)[0].trim();
                const _cacheMap = (window._lgbHeadshotCache = window._lgbHeadshotCache || {});
                const _cachedUrl = _cacheMap[playerName] || '';
                const playerHeadshot = String(l.player_headshot || l.player_photo || l.headshot_url || (espnPid ? `https://a.espncdn.com/i/headshots/${sportSlug}/players/full/${espnPid}.png` : _cachedUrl)).trim();
                const _imgId = `lgb-pimg-${String(l.ticker || playerName).replace(/[^a-zA-Z0-9]/g, '')}`;
                const _logId = `lgb-plog-${String(l.ticker || playerName).replace(/[^a-zA-Z0-9]/g, '')}`;
                const _glogCache = (window._lgbGamelogCache = window._lgbGamelogCache || {});
                const _espnLeagueMap = {
                  nba: ['basketball', 'nba'], nhl: ['hockey', 'nhl'], nfl: ['football', 'nfl'],
                  mlb: ['baseball', 'mlb'], wnba: ['basketball', 'wnba'],
                  'college-football': ['football', 'college-football'],
                  'mens-college-basketball': ['basketball', 'mens-college-basketball'],
                };
                const _fetchGamelog = (pid) => {
                  const pair = _espnLeagueMap[sportSlug];
                  if (!pid || !pair || _glogCache[playerName] !== undefined) return;
                  _glogCache[playerName] = '';
                  fetch(`https://site.web.api.espn.com/apis/common/v3/sports/${pair[0]}/${pair[1]}/athletes/${pid}/gamelog`)
                    .then(r => r.ok ? r.json() : null)
                    .then(g => {
                      const names = g?.names || [];
                      const tkU = String(l.ticker || '').toUpperCase();
                      const want = tkU.includes('AST') ? 'AST' : (tkU.includes('REB') ? 'REB' : (tkU.includes('3PT') ? '3PT' : (tkU.includes('PTS') ? 'PTS' : (sportSlug === 'nhl' ? 'A' : 'PTS'))));
                      let idx = names.indexOf(want);
                      if (idx < 0) idx = names.findIndex(n => String(n).toUpperCase().startsWith(want));
                      if (idx < 0) return;
                      const evts = g?.seasonTypes?.[0]?.categories?.[0]?.events || [];
                      const nums = evts.slice(0, 5).map(e => (e?.stats && e.stats[idx] != null) ? parseFloat(String(e.stats[idx]).split('-')[0]) : NaN).filter(n => !isNaN(n));
                      if (!nums.length) return;
                      const avg = (nums.reduce((a, b) => a + b, 0) / nums.length).toFixed(1);
                      const mLine = String(pickLabel || '').match(/(\d+(?:\.\d+)?)\+/);
                      const lineVal = mLine ? parseFloat(mLine[1]) : null;
                      let hitStr = '';
                      if (lineVal != null) {
                        const hits = nums.filter(n => isYes ? n >= lineVal : n < lineVal).length;
                        hitStr = ` · Hit ${hits}/${nums.length}`;
                      }
                      const txt = `L5 ${want}: ${nums.join(' · ')} (Avg ${avg}${hitStr})`;
                      _glogCache[playerName] = txt;
                      const el = document.getElementById(_logId);
                      if (el) el.textContent = txt;
                    }).catch(() => {});
                };
                if (isPlayerProp && espnPid && _glogCache[playerName] === undefined) _fetchGamelog(espnPid);
                if (isPlayerProp && !playerHeadshot && playerName && _cacheMap[playerName] === undefined) {
                  _cacheMap[playerName] = '';
                  fetch(`https://site.web.api.espn.com/apis/common/v3/search?query=${encodeURIComponent(playerName)}&limit=1&type=player`)
                    .then(r => r.ok ? r.json() : null)
                    .then(d => {
                      const item = d?.items?.[0];
                      const pid = item?.id;
                      if (pid) _fetchGamelog(pid);
                      const url = item?.headshot?.href || (pid ? `https://a.espncdn.com/i/headshots/${sportSlug}/players/full/${pid}.png` : '');
                      if (!url) return;
                      _cacheMap[playerName] = url;
                      const el = document.getElementById(_imgId);
                      if (el) { el.src = url; el.style.display = 'block'; }
                    }).catch(() => {});
                }
                const propLog = String(liveStatNote || hNote || l.game_log_summary || l.l10_summary || l.vetted_reason || l.rationale || '').trim();
                if (isPlayerProp) {
                  return `<div style="position:relative;min-height:110px;padding:9px 13px 10px;border-radius:12px;background:linear-gradient(180deg,rgba(18,24,38,0.96),rgba(10,14,24,0.99));border:1px solid ${borderCol};border-left:4px solid ${accentBar};display:flex;flex-direction:column;justify-content:space-between;gap:6px;box-shadow:0 6px 18px rgba(0,0,0,0.32)">
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
                      <span style="font-size:10px;font-weight:800;letter-spacing:0.1em;color:#cbd5e1;text-transform:uppercase">${esc(String(l.sport || 'PROP').toUpperCase())} · PLAYER PROP</span>
                      <span style="font-size:11px;font-weight:800;color:${isLive ? '#fca5a5' : '#94a3b8'}">${isLive ? '● ' : ''}${esc(centerClock)}</span>
                    </div>
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:12px">
                      <div style="display:flex;align-items:center;gap:12px;min-width:0">
                        <img id="${_imgId}" src="${esc(playerHeadshot)}" alt="" style="${playerHeadshot ? '' : 'display:none;'}width:62px;height:48px;border-radius:7px;object-fit:contain;object-position:bottom center;flex-shrink:0;filter:drop-shadow(0 2px 6px rgba(0,0,0,0.45))" onerror="this.style.display='none'">
                        <div style="display:flex;flex-direction:column;gap:2px;min-width:0">
                          <span style="font-size:13.5px;font-weight:900;color:#f8fafc;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(playerName)}</span>
                          <span style="font-size:10.5px;font-weight:600;color:#94a3b8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(teamL)}${teamR ? ' @ ' + esc(teamR) : ''}</span>
                        </div>
                      </div>
                      <div style="display:flex;align-items:center;gap:4px;padding:3px 9px;border-radius:999px;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.12);flex-shrink:0">
                        <span style="font-size:10px;font-weight:900;color:${isYes ? '#34d399' : '#fca5a5'}">${side}</span>
                        <span class="tn" style="font-size:11px;font-weight:900;color:${hit ? '#34d399' : (isLive ? '#38bdf8' : '#fbbf24')}">${hit ? '✓ ' : ''}${isLive || isFinal ? livePct : pct}%</span>
                        <span class="tn" style="font-size:10px;color:#94a3b8">$${(isLive || isFinal ? livePx : price).toFixed(2)}</span>
                      </div>
                    </div>
                    <div style="display:flex;flex-direction:column;gap:5px;padding-top:9px;border-top:1px solid rgba(255,255,255,0.09)">
                      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
                        <span style="font-size:11.5px;font-weight:700;color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(pickLabel)}</span>
                        <div style="display:flex;align-items:center;gap:5px;flex-shrink:0">
                          ${liveScore ? `<span style="font-size:9.5px;font-weight:800;color:#f8fafc;background:rgba(56,189,248,0.14);border:1px solid rgba(56,189,248,0.35);padding:1px 6px;border-radius:5px">${esc(liveScore)}</span>` : ''}
                          ${histPct != null ? `<span style="font-size:9.5px;font-weight:800;color:#34d399;background:rgba(16,185,129,0.12);border:1px solid rgba(52,211,153,0.28);padding:1px 6px;border-radius:5px">L10/H2H ${histPct}%</span>` : ''}
                          ${resScore != null ? `<span style="font-size:9.5px;font-weight:800;color:#c4b5fd;background:rgba(139,92,246,0.12);border:1px solid rgba(167,139,250,0.28);padding:1px 6px;border-radius:5px">Score ${resScore}</span>` : ''}
                          ${confPct != null ? `<span style="font-size:9.5px;font-weight:800;color:#38bdf8;background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.28);padding:1px 6px;border-radius:5px">Conf ${confPct}%</span>` : ''}
                        </div>
                      </div>
                      ${liveStatNote ? `<div style="display:flex;flex-direction:column;gap:4px">
                        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:10.5px;font-weight:800;color:${hit ? '#34d399' : '#fde68a'}">
                          <span>${hit ? '✓ ' : (isLive ? '● ' : '')}${esc(liveStatNote)}</span>
                          ${liveProg != null ? `<span class="tn" style="font-size:9.5px;color:#94a3b8">${Math.round(liveProg)}%</span>` : ''}
                        </div>
                        ${liveProg != null ? `<div style="height:4px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden"><div style="height:100%;width:${liveProg}%;background:${hit ? '#34d399' : '#fbbf24'};border-radius:999px;transition:width .3s"></div></div>` : ''}
                      </div>` : ''}
                      <div id="${_logId}" style="font-size:10px;color:#cbd5e1;line-height:1.35">${esc(_glogCache[playerName] || propLog || (histPct != null ? `L10/H2H hit rate: ${histPct}%` : 'Loading game log...'))}</div>
                      ${liveProg != null ? `<div style="height:3px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden"><div style="height:100%;width:${liveProg}%;background:linear-gradient(90deg,#10b981,#34d399);border-radius:999px"></div></div>` : ''}
                    </div>
                  </div>`;
                }
                return `<div style="position:relative;min-height:110px;padding:9px 13px 10px;border-radius:12px;background:linear-gradient(180deg,rgba(18,24,38,0.96),rgba(10,14,24,0.99));border:1px solid ${borderCol};border-left:4px solid ${accentBar};display:flex;flex-direction:column;justify-content:space-between;gap:6px;box-shadow:0 6px 18px rgba(0,0,0,0.32)">
                  <div style="text-align:center;font-size:10px;font-weight:800;letter-spacing:0.12em;color:#cbd5e1;text-transform:uppercase">${esc(String(l.sport || 'MATCHUP').toUpperCase())}</div>
                  <div style="display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:8px">
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;min-width:0">
                      <div style="display:flex;flex-direction:column;align-items:center;text-align:center;gap:4px;min-width:0">
                        ${logoL ? `<img src="${esc(logoL)}" alt="" style="width:40px;height:40px;object-fit:contain;filter:drop-shadow(0 2px 6px rgba(0,0,0,0.45))" onerror="this.style.display='none'">` : ''}
                        <span style="font-size:12px;font-weight:900;color:#f8fafc;line-height:1.15;word-break:break-word">${esc(teamL)}</span>
                        ${awayRec ? `<span style="font-size:10px;font-weight:600;color:#94a3b8">${esc(awayRec)}</span>` : ''}
                      </div>
                      ${scoreL !== '' ? `<span class="tn" style="font-size:26px;font-weight:900;color:#f8fafc;line-height:1">${esc(scoreL)}</span>` : ''}
                    </div>
                    <div style="display:flex;flex-direction:column;align-items:center;gap:5px;padding:0 6px">
                      <span style="font-size:11.5px;font-weight:800;color:${isLive ? '#fca5a5' : '#e2e8f0'};white-space:nowrap">${isLive ? '● ' : ''}${esc(centerClock)}</span>
                      <div style="display:flex;align-items:center;gap:4px;padding:2px 8px;border-radius:999px;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.12)">
                        <span style="font-size:9.5px;font-weight:900;color:${isYes ? '#34d399' : '#fca5a5'}">${side}</span>
                        <span class="tn" style="font-size:10.5px;font-weight:900;color:#fbbf24">${pct}%</span>
                        <span class="tn" style="font-size:9.5px;color:#94a3b8">$${price.toFixed(2)}</span>
                      </div>
                    </div>
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;min-width:0">
                      ${scoreR !== '' ? `<span class="tn" style="font-size:26px;font-weight:900;color:#f8fafc;line-height:1">${esc(scoreR)}</span>` : '<span></span>'}
                      <div style="display:flex;flex-direction:column;align-items:center;text-align:center;gap:4px;min-width:0">
                        ${logoR ? `<img src="${esc(logoR)}" alt="" style="width:40px;height:40px;object-fit:contain;filter:drop-shadow(0 2px 6px rgba(0,0,0,0.45))" onerror="this.style.display='none'">` : ''}
                        <span style="font-size:12px;font-weight:900;color:#f8fafc;line-height:1.15;word-break:break-word">${esc(teamR || 'Opponent')}</span>
                        ${homeRec ? `<span style="font-size:10px;font-weight:600;color:#94a3b8">${esc(homeRec)}</span>` : ''}
                      </div>
                    </div>
                  </div>
                  <div style="display:flex;flex-direction:column;gap:5px;padding-top:9px;border-top:1px solid rgba(255,255,255,0.09)">
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
                      <span style="font-size:11.5px;font-weight:700;color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(pickLabel)}</span>
                      <div style="display:flex;align-items:center;gap:5px;flex-shrink:0">
                        ${histPct != null ? `<span style="font-size:9.5px;font-weight:800;color:#34d399;background:rgba(16,185,129,0.12);border:1px solid rgba(52,211,153,0.28);padding:1px 6px;border-radius:5px">L10/H2H ${histPct}%</span>` : ''}
                        ${resScore != null ? `<span style="font-size:9.5px;font-weight:800;color:#c4b5fd;background:rgba(139,92,246,0.12);border:1px solid rgba(167,139,250,0.28);padding:1px 6px;border-radius:5px">Score ${resScore}</span>` : ''}
                        ${confPct != null ? `<span style="font-size:9.5px;font-weight:800;color:#38bdf8;background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.28);padding:1px 6px;border-radius:5px">Conf ${confPct}%</span>` : ''}
                      </div>
                    </div>
                    ${liveStatNote ? `<div style="font-size:10px;font-weight:800;color:${hit ? '#34d399' : '#fde68a'};line-height:1.35">${hit ? '✓ ' : (isLive ? '● ' : '')}${esc(liveStatNote)}</div>` : ''}
                    ${hNote ? `<div style="font-size:10px;color:#cbd5e1;line-height:1.4;white-space:normal;word-break:break-word">${esc(hNote)}</div>` : ''}
                    ${(l.why || l.thesis || l.research_note) ? `<div style="font-size:10px;color:#94a3b8;line-height:1.38;white-space:normal;word-break:break-word">${esc(String(l.why || l.thesis || l.research_note || '').trim())}</div>` : ''}
                    ${liveProg != null ? `<div style="height:3px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden"><div style="height:100%;width:${liveProg}%;background:linear-gradient(90deg,#10b981,#34d399);border-radius:999px"></div></div>` : ''}
                  </div>
                </div>`;
              }).join('')}
            </div></div>`;
          }
          return legs.length ? `<div class="lgb-legs-wrap"><div class="lgb-boxed-legs"${isR90 ? '' : ` style="max-height:${legs.length * 74}px"`}>
          ${legs.map(l => renderBoxedLegCard(l, legHit(l))).join('')}
        </div>
          ${(() => {
            // Upgrade #3: Live Hedge & Lock-In Profit Calculator (triggers when 1 leg remains & >=1 leg already hit)
            const wonCount = legs.filter(x => legHit(x, step)).length;
            const remLegs = legs.filter(x => !legHit(x, step));
            const wagerVal = Number(step.wager || 0);
            const potVal = Number(step.potential_payout || 0);
            if (wonCount >= 1 && remLegs.length === 1 && wagerVal > 0 && potVal > wagerVal) {
              const rem = remLegs[0];
              const remPrice = Number(rem.live_price || rem.price || 0.68);
              const oppPrice = Math.max(0.05, Math.min(0.95, 1 - remPrice));
              const oppSide = String(rem.side || 'YES').toUpperCase() === 'YES' ? 'NO' : 'YES';
              const hedgeStake = potVal * oppPrice;
              const lockProfit = (potVal * (1 - oppPrice)) - wagerVal;
              const freeRollStake = (wagerVal * oppPrice) / Math.max(0.05, 1 - oppPrice);
              const remLabel = String(rem.title || rem.team || rem.ticker || 'Final Leg');
              if (lockProfit > 0.25) {
                return `<div style="margin-top:4px;padding:6px 8px;border-radius:8px;background:linear-gradient(135deg,rgba(16,185,129,0.14),rgba(245,158,11,0.10));border:1px solid rgba(52,211,153,0.4);display:flex;flex-direction:column;gap:3px;flex-shrink:0">
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
                    <span style="font-size:9.5px;font-weight:900;color:#34d399;letter-spacing:0.06em">🛡️ LIVE HEDGE / LOCK-IN PROFIT (1 LEG LEFT)</span>
                    <span style="font-size:10px;font-weight:900;color:#fde68a;font-family:monospace">Lock +$${lockProfit.toFixed(2)}</span>
                  </div>
                  <div style="font-size:9.5px;color:#cbd5e1;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">
                    <span>Hedge <b>${oppSide}</b> on <b>${esc(remLabel)}</b> @ ${Math.round(oppPrice*100)}¢: <b>$${hedgeStake.toFixed(2)}</b> (equal profit)</span>
                    <span style="color:#94a3b8">Free-roll principal: <b>$${freeRollStake.toFixed(2)}</b></span>
                  </div>
                </div>`;
              }
            }
            return '';
          })()}
        </div>` : '<div class="lgb-loading" style="padding:20px 0">Building this step\'s picks…</div>';
        })()}

      </div>

      ${(isR90 || isStd) ? `${isStd ? actionsRowHtml : ''}<div class="lgb-view-steps-row">
        <button type="button" class="lgb-view-steps-btn" onclick="toggleR90AllLevelsView(true)">
          <span>📋 View All Steps</span>
          <span style="opacity:0.75;font-size:10px">(${allRoad.length} Steps)</span>
        </button>
      </div>` : actionsRowHtml}

    </div>`;
    }
    const stdAcc = isStd ? '#a78bfa' : '#38bdf8';
    const stdGlow = isStd ? 'rgba(139,92,246,0.4)' : 'rgba(56,189,248,0.4)';
    const showBotSteps = allRoad.length && (!(isR90 || isStd) || isAllPage);
    bot.innerHTML = showBotSteps ? `<div class="lgb ${spd?'spd':''} ${isStd?'std':''}" style="width:100%">
      <div class="lgb-card lgb-mt" style="overflow:hidden;margin-bottom:0;width:100%;border-radius:0;border-left:0;border-right:0">
        ${isAllPage ? '' : `<div class="lgb-row lgb-between" style="padding:14px 16px 10px;border-bottom:1px solid rgba(255,255,255,0.06)">
          <div style="display:flex;align-items:center;gap:8px">
            <span class="lgb-lbl" style="font-size:11px;letter-spacing:0.14em;font-weight:900;color:${stdAcc};text-shadow:0 0 10px ${stdGlow}">ALL LEVELS</span>
            <span style="font-size:9.5px;color:#94a3b8;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.08);padding:2px 7px;border-radius:999px;font-weight:800">${allRoad.length} Steps</span>
          </div>
          <button type="button" class="lgb-action-pill" style="font-size:10.5px;padding:4px 10px;border-radius:9px" onclick="lgbToggleAllRows()">
            <span id="lgb-toggle-all-text">${window.__lgbAllOpen ? '▾ Collapse All' : '▸ Expand All'}</span>
          </button>
        </div>`}
        <div style="display:flex;flex-direction:column;width:100%;padding:10px 10px 14px;box-sizing:border-box">
          ${allRoad.map(s => {
            const st = stState(s);
            const ls = s.legs || [];
            window.__lgbStepsByType = window.__lgbStepsByType || {};
            window.__lgbStepsByType[lt] = window.__lgbStepsByType[lt] || {};
            window.__lgbStepsByType[lt][s.step_number] = s;
            const isCur = (s.step_number === cur);
            const open = window.__lgbOpen[s.step_number] !== undefined ? !!window.__lgbOpen[s.step_number] : (ls.length > 0);
            const isWon = (st === 'd');
            const isLost = (st === 'l');
            const isPlaceholder = Boolean(s.is_placeholder || (ls.length > 0 && ls.every(l => l && (l.placeholder || String(l.ticker || '').toUpperCase().startsWith('PLACEHOLDER-')))));
            const phMeta = isPlaceholder ? (ls[0] || {}) : {};
            const waveBadge = (s.day_wave_index && s.day_capacity) ? `Wave ${s.day_wave_index}/${s.day_capacity}` : ((phMeta.day_wave_index && phMeta.day_capacity) ? `Wave ${phMeta.day_wave_index}/${phMeta.day_capacity}` : '');
            const r90FloorPct = Math.round(((data.custom_config && data.custom_config.min_leg_floor) || 0.88) * 100);
            const isStepLocked = !isPlaceholder && ls.length > 0 && ls.some(l => Boolean(l.step_locked));
            const lockBtnHtml = (!isWon && !isLost && !isPlaceholder && ls.length > 0 && !s.executed_order_id)
              ? `<button type="button" onclick="event.stopPropagation(); toggleLadderStepLock(${s.step_number}, '${lt}', ${!isStepLocked})" title="${isStepLocked ? 'Step is locked — click to unlock' : 'Lock step so legs cannot auto-change'}" style="padding:1px 7px;border-radius:6px;font-size:9px;font-weight:800;cursor:pointer;display:inline-flex;align-items:center;gap:3px;transition:all .15s;${isStepLocked ? 'background:rgba(245,158,11,0.2);color:#fde68a;border:1px solid rgba(245,158,11,0.5);' : 'background:rgba(255,255,255,0.06);color:#94a3b8;border:1px solid rgba(255,255,255,0.14);'}">${isStepLocked ? '🔒 Locked' : '🔓 Lock'}</button>`
              : '';
            const combPct = (s.profit_pct !== undefined && s.profit_pct !== null) ? Math.round(Number(s.profit_pct)) : (isPlaceholder ? (isR90 ? 65 : 100) : (s.combined_odds ? Math.round(((1 / Number(s.combined_odds)) - 1) * 95) : 100));
            
            return `
            <div class="lgb-level-accordion ${isCur ? 'is-current' : ''} ${isWon ? 'is-won' : ''}">
              <!-- Level Summary Header (Frosted Glass Concept 1) -->
              <div onclick="lgbToggleRow(${s.step_number})" style="display:flex;align-items:center;justify-content:space-between;padding:10px 12px;cursor:pointer;user-select:none;gap:10px;width:100%;box-sizing:border-box">
                <div style="display:flex;align-items:center;gap:10px;min-width:0">
                  <div style="width:30px;height:30px;border-radius:9px;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:900;flex-shrink:0;${isWon ? 'background:rgba(52,211,153,0.18);color:#34d399;border:1px solid rgba(52,211,153,0.45);box-shadow:0 0 10px rgba(52,211,153,0.2);' : (isCur ? (isStd ? 'background:linear-gradient(180deg,rgba(139,92,246,0.28) 0%,rgba(76,29,149,0.22) 100%);color:#c4b5fd;border:1px solid rgba(167,139,250,0.55);box-shadow:0 0 12px -1px rgba(139,92,246,0.5);' : 'background:linear-gradient(180deg,rgba(56,189,248,0.25) 0%,rgba(14,165,233,0.15) 100%);color:#38bdf8;border:1px solid rgba(56,189,248,0.5);box-shadow:0 0 12px -1px rgba(56,189,248,0.5);') : 'background:rgba(255,255,255,0.06);color:#94a3b8;border:1px solid rgba(255,255,255,0.09);')}">
                    ${isWon ? '✓' : s.step_number}
                  </div>
                  <div style="display:flex;flex-direction:column;gap:4px;min-width:0;flex:1">
                    <div style="display:flex;align-items:center;gap:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">
                      ${(() => {
                        let minMs = 0;
                        let maxMs = 0;
                        if (ls && ls.length > 0) {
                          ls.forEach(l => {
                            const ld = okDate(l.start_time);
                            if (ld) {
                              if (!minMs || ld.getTime() < minMs) minMs = ld.getTime();
                              const ed = okDate(l.est_end_time) || new Date(ld.getTime() + 150 * 60 * 1000);
                              if (ed.getTime() > maxMs) maxMs = ed.getTime();
                            }
                          });
                        }
                        const stDate = minMs ? new Date(minMs) : okDate(s.start_time);
                        const dayLbl = stDate ? day(stDate.toISOString()) : 'Date TBD';
                        if (!stDate) return `<span style="font-size:12.5px;font-weight:900;color:#f8fafc">${dayLbl}</span>`;
                        let endDate = isWon && okDate(s.settle_time) ? okDate(s.settle_time) : okDate(s.est_end_time || s.settle_time);
                        if (!isWon && maxMs > 0 && (!endDate || endDate.getTime() <= stDate.getTime() || endDate.getTime() < maxMs)) {
                          endDate = new Date(maxMs);
                        }
                        if (endDate && endDate.getTime() <= stDate.getTime()) {
                          endDate = new Date(stDate.getTime() + 150 * 60 * 1000);
                        }
                        const stStr = stDate.toLocaleTimeString(undefined, {hour:'numeric', minute:'2-digit'});
                        const endStr = endDate ? (' → ' + endDate.toLocaleTimeString(undefined, {hour:'numeric', minute:'2-digit'})) : '';
                        return `<span style="font-size:12.5px;font-weight:900;color:#f8fafc">${dayLbl}</span><span style="font-size:11px;font-family:monospace;color:#64748b">• ${stStr}${endStr}</span>`;
                      })()}
                    </div>
                    <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
                      ${isWon ? '<span class="lgb-badge won" style="padding:1px 6px;font-size:9px">Won</span>' : (isLost ? '<span class="lgb-badge lost" style="padding:1px 6px;font-size:9px">Lost</span>' : (isPlaceholder ? `<span class="lgb-badge" style="background:rgba(245,158,11,0.16);color:#fcd34d;border:1px solid rgba(245,158,11,0.42);padding:1px 6px;font-size:8.5px;font-weight:900">⏳ Placeholder</span>` : (isCur ? `<span class="lgb-badge" style="${isStd ? 'background:rgba(139,92,246,0.18);color:#c4b5fd;border:1px solid rgba(167,139,250,0.45);' : 'background:rgba(56,189,248,0.18);color:#38bdf8;border:1px solid rgba(56,189,248,0.45);'}padding:1px 6px;font-size:9px;font-weight:900;text-transform:uppercase;letter-spacing:0.04em">Current Step</span>` : '<span class="lgb-badge" style="background:rgba(16,185,129,0.12);color:#6ee7b7;border:1px solid rgba(16,185,129,0.3);padding:1px 6px;font-size:8.5px">No Overlap</span>')))}
                      ${waveBadge ? `<span class="lgb-badge" style="background:rgba(56,189,248,0.10);color:#93c5fd;border:1px solid rgba(56,189,248,0.28);padding:1px 6px;font-size:8.5px;font-weight:800">${waveBadge}</span>` : ''}
                      ${(!isPlaceholder && !isWon && !isLost && (s.deploy_certified || (ls.length > 0 && ls.every(l => l && l.deploy_certified)))) ? '<span class="lgb-badge won" style="padding:1px 6px;font-size:8.5px;font-weight:900">✓ Deploy Ready</span>' : ''}
                      ${((isPlaceholder || ls.length === 0) && !isWon && !isLost) ? `<button type="button" onclick="event.stopPropagation(); triggerStepWaveResearch(${s.step_number}, '${lt}', this)" style="padding:2px 8px;border-radius:6px;font-size:9.5px;font-weight:800;cursor:pointer;background:rgba(56,189,248,0.14);color:#7dd3fc;border:1px solid rgba(56,189,248,0.38);display:inline-flex;align-items:center;gap:4px;">🔍 Research Wave</button>` : ''}
                      ${lockBtnHtml}
                    </div>
                    <div style="display:flex;align-items:center;gap:6px;font-size:11px;color:#94a3b8;white-space:nowrap">
                      <span style="background:rgba(255,255,255,0.06);padding:1px 6px;border-radius:4px;color:#cbd5e1;font-weight:700">${(() => { const cfgLegs = Number(s.leg_count || (data.custom_config && data.custom_config.legs_per_step) || (lt==='STANDARD'?2:ls.length)); const n = isPlaceholder ? cfgLegs : (ls.length || cfgLegs); const band = cfgLegs===1 ? '43-63%' : (cfgLegs===3 ? '72-88%' : (cfgLegs===4 ? '78-92%' : '70-75%')); return `${n} ${n===1?'Leg':'Legs'}${lt==='STANDARD' ? ` (${band})` : (lt==='COMPOUNDER_100' ? ` (${r90FloorPct}-95%)` : '')}`; })()}</span>
                      <span>•</span>
                      <span>${(() => { const rawC = isPlaceholder ? (isR90 ? 0.50 : 0.48) : Number(s.combined_odds || s.combined_price || 0); const cp = rawC > 1 ? (1 / rawC) : rawC; if (cp > 0 && cp < 1) { const am = cp > 0.5 ? '-' + Math.round((cp/(1-cp))*100) : (cp === 0.5 ? '+100' : '+' + Math.round(((1-cp)/cp)*100)); return `${am} (${(1/cp).toFixed(2)}x)`; } return (ls.length && !isPlaceholder) ? 'Compounded' : 'Awaiting Slate'; })()}</span>
                    </div>
                  </div>
                </div>
                <div style="text-align:right;flex-shrink:0;display:flex;flex-direction:column;align-items:flex-end;gap:1px">
                  <span class="tn" style="font-size:15px;font-weight:900;color:#fff">${$0(s.projected_payout || s.potential_payout || 0)}</span>
                  <span class="sb tn" style="font-size:10px;font-weight:900;color:#34d399">+${combPct}%</span>
                  <span id="lgb-step-toggle-btn-${s.step_number}" style="font-size:10px;color:${isStd ? '#a78bfa' : 'var(--acc2)'};font-weight:800;margin-top:2px">${open ? '▲ Hide' : '▼ View'}</span>
                </div>
              </div>

              <!-- Single Unified Container for Step Parlay Legs (compact) -->
              <div id="lgb-step-content-${s.step_number}" class="lgb-step-content" style="display:${open ? 'block' : 'none'};width:100%">
                ${(ls.length && !isPlaceholder) ? `
                <div style="padding:0 10px 10px;width:100%;box-sizing:border-box">
                  <div class="lgb-unified-container">
                    ${ls.map((l, i) => {
                      const h = legHit(l);
                      const side = (l.side || 'YES').toUpperCase();
                      const livePrice = l.live_price !== undefined ? Number(l.live_price) : Number(l.price || 0.94);
                      let odds = l.live_odds_pct !== undefined ? l.live_odds_pct : (l.odds_pct || Math.round(Number(l.price || 0.94) * 100));
                      if (side === 'NO' && odds < 40 && (Number(l.price || 0) >= 0.70 || Number(l.odds_pct || 0) >= 70)) {
                        odds = 100 - odds;
                      }
                      const hist = l.historical_hit_rate ? Math.round(Number(l.historical_hit_rate)) : null;
                      const sp = (l.sport || 'SPORTS').toUpperCase();
                      const rawMatch = String(l.matchup || l.title || 'Event Matchup').trim();
                      const cleanGame = rawMatch.replace(/\s*\([^)]*\)/g, '').trim() || rawMatch;
                      const pickText = lgbLegPickText(l);
                      const stDate = okDate(l.start_time);
                      const isStarted = stDate && (Date.now() >= stDate.getTime());
                      const isExpiredGame = stDate && ((Date.now() - stDate.getTime()) > 4.5 * 3600 * 1000);
                      const isLegFinal = Boolean(l.is_final || isWon || isLost || (!l.is_live && isExpiredGame));
                      const isLegLive = Boolean(!isLegFinal && (l.is_live || (isStarted && !h)));
                      const canSwap = !s.executed_order_id && st !== 'd' && st !== 'l' && !isLegLive && !isLegFinal;
                      const kick = l.kickoff_display ? (l.kickoff_display.split(', ')[1] || l.kickoff_display) : tm(l.start_time);
                      const statusTag = isLegFinal ? `<span class="lgb-mini-tag ${h || isWon ? 'live' : 'fin'}">✓ FINAL</span>` : (l.is_live ? `<span class="lgb-mini-tag live">● LIVE</span>` : (isStarted ? `<span class="lgb-mini-tag live">● IN PLAY</span>` : ''));
                      const oddsCls = h ? 'won' : (isLegLive ? 'live' : '');
                      return `
                      <div class="lgb-leg-row ${i > 0 ? 'sep' : ''}">
                        <span class="lgb-leg-ic">${ic(l.sport)}</span>
                        <div class="lgb-leg-main">
                          <div class="lgb-leg-l1">
                            <span class="lgb-leg-sp">${sp}</span>
                            <span class="lgb-leg-game">${esc(cleanGame)}</span>
                          </div>
                          <div class="lgb-leg-l2">
                            <span class="lgb-pick-pill ${side === 'NO' ? 'no' : 'yes'}">${side}</span>
                            <span class="lgb-leg-pick">${esc(pickText)}</span>
                            ${hist ? `<span class="lgb-leg-hist">⚡${hist}%</span>` : ''}
                          </div>
                        </div>
                        <div class="lgb-leg-right" style="display:flex;flex-direction:column;align-items:flex-end;gap:3px;flex-shrink:0">
                          ${statusTag ? statusTag : `<span class="lgb-leg-time" style="margin:0;font-size:9.5px;line-height:1">${kick}</span>`}
                          <div style="display:flex;align-items:center;gap:5px">
                            <span class="tn lgb-leg-odds ${oddsCls}">${h ? '✓ ' : ''}${odds}%</span>
                            ${canSwap ? `<button type="button" class="lgb-swap-btn" onclick="event.stopPropagation();openLadderLegSwapModal(${s.step_number}, '${esc(l.ticker || '')}', '${esc(lt)}')" title="Swap leg" aria-label="Swap leg">⇄</button>` : ''}
                          </div>
                        </div>
                      </div>`;
                    }).join('')}
                  </div>
                </div>
              ` : `<div style="font-size:10.5px;color:${isPlaceholder ? '#fcd34d' : 'var(--mut)'};font-style:${isPlaceholder ? 'normal' : 'italic'};margin:0 10px 8px;padding:8px 10px;border-radius:8px;background:${isPlaceholder ? 'rgba(245,158,11,0.07)' : 'rgba(255,255,255,0.02)'};border:1px dashed ${isPlaceholder ? 'rgba(245,158,11,0.35)' : 'rgba(255,255,255,0.08)'}">${lt === 'COMPOUNDER_100' ? esc(s.placeholder_reason || (phMeta.matchup ? `⏳ ${phMeta.matchup} — ${phMeta.line || `awaiting ${r90FloorPct}¢–95¢ legs`}` : `Picker will curate ${r90FloorPct}¢–95¢ favorites when markets open`)) : 'Engine locks 2 legs (70¢–75¢) when markets open'}</div>`}
              </div>
            </div>`;
          }).join('')}
        </div>
      </div>
    </div>` : '';
    if (typeof window.applySportsLadderTabVisibility === 'function') {
      window.applySportsLadderTabVisibility();
    }
    window.syncLgbViewportFit();
    requestAnimationFrame(window.syncLgbViewportFit);
    if (!window.__lgbFitBound) {
      window.__lgbFitBound = true;
      window.addEventListener('resize', window.syncLgbViewportFit, { passive: true });
    }
  };

  // --------------------------------------------------------------------------
  // Ladder Customizer & Reset Modal State and Controllers
  // --------------------------------------------------------------------------

    window.__ladderModalState = {
    mode: 'customize',
    ladder_type: 'STANDARD',
    starting_stake: 10.0,
    // Core Ladder (STANDARD) parameters — Empirically Vetted Sports & Props
    legs_per_step: 2,
    target_odds: 0.55,
    active_leagues: ['NBA', 'NHL', 'NCAAF', 'NFL', 'SOC'],
    market_types: ['MONEYLINE', 'SPREAD', 'TOTAL', 'PLAYER_PROP'],
    // 90% Rollover (COMPOUNDER_100) parameters
    r90_legs_per_step: 5,
    r90_min_leg_floor: 0.88,
    r90_target_steps: 15,
    r90_guards: ['BAN_NBA_OVERS', 'Q4_CLOCK_GUARD', 'ALT_SPREADS_UNDERS', 'NBA_NHL_MLB', 'NFL_NCAAF', 'SOCCER_9'],
    auto_rollover: true,
    is_enabled: false
  };

  // Lock page scroll while modal is open & attach backdrop click handlers without inline [onclick]
  (function(){
    let savedY = 0;
    const sync = () => {
      const anyOpen = !!document.querySelector('.lgb-modal-overlay.open');
      const html = document.documentElement;
      const locked = html.classList.contains('lgb-modal-lock');
      if (anyOpen && !locked) {
        savedY = window.scrollY || window.pageYOffset || 0;
        document.body.style.top = (-savedY) + 'px';
        html.classList.add('lgb-modal-lock');
      } else if (!anyOpen && locked) {
        html.classList.remove('lgb-modal-lock');
        document.body.style.top = '';
        window.scrollTo(0, savedY);
      }
    };
    if (typeof MutationObserver !== 'undefined') {
      new MutationObserver(sync).observe(document.body, { attributes: true, subtree: true, attributeFilter: ['class'] });
    }
    document.addEventListener('click', function(e) {
      const t = e.target;
      if (!t || !t.classList || !t.classList.contains('lgb-modal-overlay')) return;
      if (t.id === 'ladder-customizer-modal') closeLadderCustomizerModal();
      else if (t.id === 'ladder-leg-swap-modal') closeLadderLegSwapModal();
      else if (t.id === 'singles-customizer-modal' && typeof closeSinglesCustomizerModal === 'function') closeSinglesCustomizerModal();
      else if (t.id === 'shadow-income-customizer-modal' && typeof closeShadowIncomeCustomizerModal === 'function') closeShadowIncomeCustomizerModal();
    });
    document.addEventListener('keydown', function(e) {
      if (e.key === 'Escape') {
        const shadowModal = document.getElementById('shadow-income-customizer-modal');
        if (shadowModal && shadowModal.classList.contains('open') && typeof closeShadowIncomeCustomizerModal === 'function') {
          closeShadowIncomeCustomizerModal();
        }
      }
    });
  // Immediate boot render as soon as sports_ladder_board.js finishes loading (eliminates 10s interval wait!)
  try {
    const _isSpNow = (window.currentUniverse === 'SPORTS') ||
      (localStorage.getItem('preferred_universe') === 'SPORTS') ||
      (localStorage.getItem('selected_universe') === 'SPORTS');
    if (_isSpNow && typeof window.loadSportsLadder === 'function') {
      window.loadSportsLadder(false);
    }
  } catch (_) {}
  })();

  window.toggleLadderStepLock = async function(stepNumber, ladderType, nextLocked) {
    try {
      const uid = window.currentUserId || 7;
      const lt = String(ladderType || window.__currentLadderType || 'COMPOUNDER_100').toUpperCase();
      const cachedStep = (window.__lgbStepsByType && window.__lgbStepsByType[lt] && window.__lgbStepsByType[lt][Number(stepNumber)]) || null;
      const payload = {
        user_id: uid,
        ladder_type: lt,
        step_number: Number(stepNumber),
        locked: Boolean(nextLocked)
      };
      if (cachedStep && Array.isArray(cachedStep.legs) && cachedStep.legs.length > 0) {
        payload.legs = cachedStep.legs;
        payload.wager = cachedStep.wager;
        payload.combined_odds = cachedStep.combined_price || cachedStep.combined_odds;
        payload.potential_payout = cachedStep.projected_payout || cachedStep.potential_payout;
        payload.start_time = cachedStep.start_time;
      }
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/toggle_lock?user_id=${uid}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      if (typeof showToast === 'function') {
        showToast(data.message || (nextLocked ? `Step ${stepNumber} locked 🔒` : `Step ${stepNumber} unlocked 🔓`), 'success');
      }
      if (typeof loadSportsLadder === 'function') {
        await loadSportsLadder(true);
      } else if (typeof window.switchLadderType === 'function') {
        window.switchLadderType(lt);
      }
    } catch (err) {
      console.error('[Ladder] toggleLadderStepLock error:', err);
      if (typeof showToast === 'function') {
        showToast('Failed to toggle step lock', 'error');
      }
    }
  };

  window.openLadderCustomizerModal = function(mode = 'customize', ladderType = null) {
    const modal = document.getElementById('ladder-customizer-modal');
    const sheet = document.getElementById('ladder-modal-sheet');
    if (!modal) return;

    const lt = String(ladderType || window.__currentLadderType || 'STANDARD').toUpperCase();
    const isR90 = (lt === 'COMPOUNDER_100');

    const activeData = isR90 ? window.__rollover90Data : window.__ladderData;
    const srvCfg = (activeData && activeData.custom_config) || {};

    // Load saved preferences from server config & localStorage keys per ladder type
    try {
      const savedStd = JSON.parse(localStorage.getItem('core_ladder_custom_config') || '{}');
      const stdL = (!isR90 && srvCfg.legs_per_step) ? srvCfg.legs_per_step : savedStd.legs_per_step;
      const stdO = (!isR90 && srvCfg.target_odds) ? srvCfg.target_odds : savedStd.target_odds;
      const stdLg = (!isR90 && Array.isArray(srvCfg.active_leagues) && srvCfg.active_leagues.length)
        ? srvCfg.active_leagues
        : (Array.isArray(savedStd.active_leagues) && savedStd.active_leagues.length ? savedStd.active_leagues : ['NBA', 'NHL', 'NCAAF', 'NFL', 'SOC']);
      const stdMt = (!isR90 && Array.isArray(srvCfg.market_types) && srvCfg.market_types.length)
        ? srvCfg.market_types
        : (Array.isArray(savedStd.market_types) && savedStd.market_types.length ? savedStd.market_types : ['MONEYLINE', 'SPREAD', 'TOTAL', 'PLAYER_PROP']);
      if (stdL) window.__ladderModalState.legs_per_step = parseInt(stdL);
      if (stdO) window.__ladderModalState.target_odds = parseFloat(stdO);
      window.__ladderModalState.active_leagues = stdLg;
      window.__ladderModalState.market_types = stdMt;

      const savedR90 = JSON.parse(localStorage.getItem('rollover_90_custom_config') || '{}');
      if (savedR90.r90_legs_per_step) window.__ladderModalState.r90_legs_per_step = parseInt(savedR90.r90_legs_per_step);
      if (savedR90.r90_min_leg_floor) window.__ladderModalState.r90_min_leg_floor = parseFloat(savedR90.r90_min_leg_floor);
      if (savedR90.r90_target_steps) window.__ladderModalState.r90_target_steps = parseInt(savedR90.r90_target_steps);
      if (Array.isArray(savedR90.r90_guards)) window.__ladderModalState.r90_guards = savedR90.r90_guards;
    } catch (_) {}

    // Server custom_config is always the source of truth over stale localStorage
    if (isR90 && srvCfg && typeof srvCfg === 'object') {
      if (srvCfg.legs_per_step) window.__ladderModalState.r90_legs_per_step = parseInt(srvCfg.legs_per_step);
      if (srvCfg.min_leg_floor) window.__ladderModalState.r90_min_leg_floor = parseFloat(srvCfg.min_leg_floor);
      if (srvCfg.target_steps) window.__ladderModalState.r90_target_steps = parseInt(srvCfg.target_steps);
      if (Array.isArray(srvCfg.guards)) window.__ladderModalState.r90_guards = srvCfg.guards;
    }
    const chal = (activeData && activeData.challenge) || {};
    const curStake = Number(chal.starting_stake || 10.0);
    const curAuto = (chal.auto_rollover !== undefined) ? Boolean(chal.auto_rollover) : true;
    const curEnabled = (chal.is_enabled !== undefined) ? Boolean(chal.is_enabled) : (chal.status === 'ACTIVE');

    window.__ladderModalState.mode = mode;
    window.__ladderModalState.ladder_type = lt;
    window.__ladderModalState.starting_stake = curStake;
    window.__ladderModalState.auto_rollover = curAuto;
    window.__ladderModalState.is_enabled = curEnabled;

    if (sheet) {
      sheet.classList.toggle('r90', isR90);
    }

    const coreSec = document.getElementById('lgb-core-custom-sections');
    const r90Sec = document.getElementById('lgb-r90-custom-sections');
    if (coreSec) coreSec.style.display = isR90 ? 'none' : 'flex';
    if (r90Sec) r90Sec.style.display = isR90 ? 'flex' : 'none';

    const heading = document.getElementById('lgb-modal-heading');
    const icon = document.getElementById('lgb-modal-icon');
    const actionBtn = document.getElementById('lgb-modal-action-btn');
    const input = document.getElementById('lgb-modal-stake-input');
    const subhead = document.getElementById('lgb-modal-subheading');
    const badge = document.getElementById('lgb-modal-steps-badge');

    if (mode === 'reset') {
      if (heading) {
        heading.textContent = isR90 ? 'Reset 100% Compounder' : 'Reset Core Ladder';
        heading.style.color = isR90 ? '#6ee7b7' : '#67e8f9';
      }
      if (subhead) subhead.textContent = isR90 ? 'Reset 100% Compounder back to Level 1 / Step 1' : 'Reset Core Ladder back to Level 1 / Step 1';
      if (icon) icon.textContent = '↺';
      if (badge) {
        badge.textContent = 'RESET';
        badge.className = 'px-1.5 py-0.5 rounded text-[9px] font-black uppercase tracking-wider bg-rose-500/20 text-rose-300 border border-rose-500/30';
      }
      if (actionBtn) {
        actionBtn.className = 'lgb-modal-btn-reset';
        actionBtn.textContent = isR90 ? '↺ Reset 100% Compounder to Step 1' : '↺ Reset Core Ladder to Step 1';
      }
    } else if (isR90) {
      if (heading) {
        heading.textContent = '100% Compounder Strategy';
        heading.style.color = '#6ee7b7';
      }
      if (subhead) subhead.textContent = `${window.__ladderModalState.r90_target_steps || 15}-Step Heavy-Favorite Compounding Desk`;
      if (icon) icon.textContent = '🔥';
      if (badge) {
        badge.textContent = `${window.__ladderModalState.r90_target_steps || 15} STEPS`;
        badge.className = 'px-1.5 py-0.5 rounded text-[9px] font-black uppercase tracking-wider bg-emerald-500/20 text-emerald-300 border border-emerald-500/30';
      }
      if (actionBtn) {
        actionBtn.className = 'lgb-modal-btn-save';
        actionBtn.textContent = '💾 Save 100% Compounder Config';
      }
    } else {
      if (heading) {
        heading.textContent = 'Core Ladder Strategy';
        heading.style.color = '#67e8f9';
      }
      if (subhead) subhead.textContent = '10-Step Autonomous Compounding Desk';
      if (icon) icon.textContent = '🛡️';
      if (badge) {
        badge.textContent = '10 STEPS';
        badge.className = 'px-1.5 py-0.5 rounded text-[9px] font-black uppercase tracking-wider bg-cyan-500/20 text-cyan-300 border border-cyan-500/30';
      }
      if (actionBtn) {
        actionBtn.className = 'lgb-modal-btn-save';
        actionBtn.textContent = '💾 Save Core Ladder Config';
      }
    }

    if (input) input.value = curStake.toFixed(2);
    setLadderModalPresetHighlight(curStake);

    if (isR90) {
      setR90ModalLegs(window.__ladderModalState.r90_legs_per_step, false);
      setR90ModalFloor(window.__ladderModalState.r90_min_leg_floor, false);
      setR90ModalSteps(window.__ladderModalState.r90_target_steps, false);
      syncR90ModalGuards();
    } else {
      const savedCoreSteps = (srvCfg && srvCfg.target_steps) ? parseInt(srvCfg.target_steps) : (parseInt((JSON.parse(localStorage.getItem('core_ladder_custom_config') || '{}')).target_steps) || 10);
      window.__ladderModalState.target_steps = Math.max(5, Math.min(10, savedCoreSteps));
      setLadderModalLegs(window.__ladderModalState.legs_per_step, false);
      setCoreModalSteps(window.__ladderModalState.target_steps, false);
      onLadderModalOddsInput(window.__ladderModalState.target_odds, false);
      syncLadderModalLeagues();
      syncLadderModalMarketTypes();
    }

    syncLadderModalToggles();
    recalcLadderModalForecast();

    modal.classList.add('open');
  };

  window.closeLadderCustomizerModal = function() {
    const modal = document.getElementById('ladder-customizer-modal');
    if (modal) modal.classList.remove('open');
  };

  window.setLadderModalPresetStake = function(val) {
    const s = parseFloat(val) || 10.0;
    window.__ladderModalState.starting_stake = s;
    const input = document.getElementById('lgb-modal-stake-input');
    if (input) input.value = s.toFixed(2);
    setLadderModalPresetHighlight(s);
    recalcLadderModalForecast();
  };

  function setLadderModalPresetHighlight(val) {
    const btns = document.querySelectorAll('.lgb-modal-preset-btn');
    btns.forEach(b => {
      const p = parseFloat(b.textContent.replace('$', ''));
      if (Math.abs(p - val) < 0.001) b.classList.add('active');
      else b.classList.remove('active');
    });
  }

  window.onLadderModalStakeInput = function(val) {
    let s = parseFloat(val);
    if (isNaN(s) || s < 0.10) s = 0.10;
    if (s > 10000.0) s = 10000.0;
    window.__ladderModalState.starting_stake = s;
    setLadderModalPresetHighlight(s);
    recalcLadderModalForecast();
  };

  window.setCoreModalSteps = function(stepCount, doRecalc = true) {
    let st = parseInt(stepCount);
    if (isNaN(st)) st = 10;
    st = Math.max(5, Math.min(10, st));
    window.__ladderModalState.target_steps = st;
    for (let i = 5; i <= 10; i++) {
      const btn = document.getElementById(`lgb-core-steps-btn-${i}`);
      if (!btn) continue;
      if (i === st) {
        btn.className = 'py-1.5 rounded-lg font-mono text-xs font-bold border border-cyan-500/50 bg-cyan-500/20 text-cyan-300 transition-all';
      } else {
        btn.className = 'py-1.5 rounded-lg font-mono text-xs font-bold border border-white/10 bg-black/40 text-gray-300 hover:border-cyan-500/40 transition-all';
      }
    }
    const inp = document.getElementById('lgb-core-steps-input');
    if (inp && Number(inp.value) !== st) inp.value = st;
    const badge = document.getElementById('lgb-core-steps-badge');
    if (badge) badge.textContent = `${st} STEPS`;
    if (doRecalc) recalcLadderModalForecast();
  };

  window.setLadderModalLegs = function(count, doRecalc = true) {
    window.__ladderModalState.legs_per_step = parseInt(count) || 2;
    for (let i = 1; i <= 4; i++) {
      const btn = document.getElementById(`lgb-legs-btn-${i}`);
      if (!btn) continue;
      if (i === window.__ladderModalState.legs_per_step) {
        btn.className = 'py-2 rounded-lg font-mono text-xs font-bold border border-cyan-500/50 bg-cyan-500/20 text-cyan-300 transition-all';
      } else {
        btn.className = 'py-2 rounded-lg font-mono text-xs font-bold border border-white/10 bg-black/40 text-gray-300 hover:border-cyan-500/40 transition-all';
      }
    }
    const badge = document.getElementById('lgb-modal-legs-badge');
    if (badge) {
      const labels = {
        1: '1 LEG (SINGLE)',
        2: '2 LEGS (RECOMMENDED)',
        3: '3 LEGS (BALANCED)',
        4: '4 LEGS (TURBO)'
      };
      badge.textContent = labels[window.__ladderModalState.legs_per_step] || `${window.__ladderModalState.legs_per_step} LEGS`;
    }
    if (doRecalc) recalcLadderModalForecast();
  };

  function _refreshR90LegsBadge() {
    const badge = document.getElementById('lgb-r90-legs-badge');
    if (!badge) return;
    const legs = parseInt(window.__ladderModalState.r90_legs_per_step) || 5;
    const floor = parseFloat(window.__ladderModalState.r90_min_leg_floor) || 0.88;
    const avgLeg = Math.min(0.95, floor + 0.01);
    const comb = Math.max(0.15, Math.min(0.92, Math.pow(avgLeg, legs)));
    const fee = Math.min(0.02, 0.07 * comb * (1.0 - comb));
    const estRoi = Math.round(((1.0 / Math.min(0.95, comb + fee)) - 1.0) * 100);
    badge.textContent = `${legs} LEGS (~+${estRoi}% NET @ ${Math.round(floor * 100)}¢+)`;
  }

  window.setR90ModalLegs = function(count, doRecalc = true) {
    window.__ladderModalState.r90_legs_per_step = parseInt(count) || 5;
    [5, 6, 7, 8].forEach(i => {
      const btn = document.getElementById(`lgb-r90-legs-btn-${i}`);
      if (!btn) return;
      if (i === window.__ladderModalState.r90_legs_per_step) {
        btn.className = 'py-2 rounded-lg font-mono text-xs font-bold border border-emerald-500/50 bg-emerald-500/20 text-emerald-300 transition-all';
      } else {
        btn.className = 'py-2 rounded-lg font-mono text-xs font-bold border border-white/10 bg-black/40 text-gray-300 hover:border-emerald-500/40 transition-all';
      }
    });
    _refreshR90LegsBadge();
    if (doRecalc) recalcLadderModalForecast();
  };

  window.setR90ModalFloor = function(floorVal, doRecalc = true) {
    const fl = parseFloat(floorVal) || 0.85;
    window.__ladderModalState.r90_min_leg_floor = fl;
    [85, 88, 90, 92].forEach(cents => {
      const btn = document.getElementById(`lgb-r90-floor-btn-${cents}`);
      if (!btn) return;
      if (Math.round(fl * 100) === cents) {
        btn.className = 'py-2 rounded-lg font-mono text-[11px] font-bold border border-emerald-500/50 bg-emerald-500/20 text-emerald-300 transition-all';
      } else {
        btn.className = 'py-2 rounded-lg font-mono text-[11px] font-bold border border-white/10 bg-black/40 text-gray-300 hover:border-emerald-500/40 transition-all';
      }
    });
    const badge = document.getElementById('lgb-r90-floor-badge');
    if (badge) {
      const cents = Math.round(fl * 100);
      const ceilCents = cents <= 85 ? 92 : 95;
      badge.textContent = `${cents}¢–${ceilCents}¢ CORRIDOR`;
    }
    _refreshR90LegsBadge();
    if (doRecalc) recalcLadderModalForecast();
  };

  window.setR90ModalSteps = function(stepCount, doRecalc = true) {
    const st = parseInt(stepCount) || 15;
    window.__ladderModalState.r90_target_steps = st;
    [10, 15, 20].forEach(n => {
      const btn = document.getElementById(`lgb-r90-steps-btn-${n}`);
      if (!btn) return;
      if (n === st) {
        btn.className = 'py-1.5 rounded-lg font-mono text-xs font-bold border border-emerald-500/50 bg-emerald-500/20 text-emerald-300 transition-all';
      } else {
        btn.className = 'py-1.5 rounded-lg font-mono text-xs font-bold border border-white/10 bg-black/40 text-gray-300 hover:border-emerald-500/40 transition-all';
      }
    });
    const badge = document.getElementById('lgb-modal-steps-badge');
    if (badge && window.__ladderModalState.mode !== 'reset' && window.__ladderModalState.ladder_type === 'COMPOUNDER_100') {
      badge.textContent = `${st} STEPS`;
    }
    const subhead = document.getElementById('lgb-modal-subheading');
    if (subhead && window.__ladderModalState.mode !== 'reset' && window.__ladderModalState.ladder_type === 'COMPOUNDER_100') {
      subhead.textContent = `${st}-Step Heavy-Favorite Compounding Desk`;
    }
    if (doRecalc) recalcLadderModalForecast();
  };

  window.toggleR90ModalGuard = function(el) {
    const g = el.getAttribute('data-guard');
    if (!g) return;
    const SLATES = ['NBA_NHL_MLB', 'NFL_NCAAF', 'SOCCER_9'];
    const set = new Set(window.__ladderModalState.r90_guards || []);
    if (el.classList.contains('active') && SLATES.includes(g)) {
      const activeSlates = SLATES.filter(s => set.has(s));
      if (activeSlates.length <= 1) {
        if (typeof showToast === 'function') showToast('Keep at least 1 sport slate enabled.', 'warning');
        return;
      }
    }
    el.classList.toggle('active');
    if (el.classList.contains('active')) set.add(g);
    else set.delete(g);
    window.__ladderModalState.r90_guards = Array.from(set);
  };

  function syncR90ModalGuards() {
    const chips = document.querySelectorAll('#lgb-r90-guard-chips .lgb-modal-chip');
    const active = window.__ladderModalState.r90_guards || [];
    chips.forEach(c => {
      const g = c.getAttribute('data-guard');
      if (active.includes(g)) c.classList.add('active');
      else c.classList.remove('active');
    });
  }

  window.onLadderModalOddsSlider = function(val) {
    const price = parseInt(val) / 100.0;
    window.__ladderModalState.target_odds = price;
    const input = document.getElementById('lgb-modal-odds-input');
    if (input) input.value = price.toFixed(2);
    updateOddsLabel(price);
    recalcLadderModalForecast();
  };

  window.onLadderModalOddsInput = function(val, doRecalc = true) {
    let price = parseFloat(val);
    if (isNaN(price) || price < 0.40) price = 0.40;
    if (price > 0.85) price = 0.85;
    window.__ladderModalState.target_odds = price;
    const slider = document.getElementById('lgb-modal-odds-slider');
    if (slider) slider.value = Math.round(price * 100);
    updateOddsLabel(price);
    if (doRecalc) recalcLadderModalForecast();
  };

  function updateOddsLabel(price) {
    const label = document.getElementById('lgb-modal-odds-label');
    if (!label) return;
    const cents = Math.round(price * 100);
    let american = '';
    if (price >= 0.50) {
      const num = Math.round((price / (1.0 - price)) * 100);
      american = `-${num}`;
    } else {
      const num = Math.round(((1.0 - price) / price) * 100);
      american = `+${num}`;
    }
    label.textContent = `${american} (${cents}¢ Implied)`;
  }

  function recalcLadderModalForecast() {
    const state = window.__ladderModalState;
    const s = Number(state.starting_stake) || 10.0;
    const isR90 = (state.ladder_type === 'COMPOUNDER_100');

    let mult = 1.8868;
    let steps = 10;
    let labelText = '';

    if (isR90) {
      steps = Number(state.r90_target_steps) || 15;
      const legs = Number(state.r90_legs_per_step) || 5;
      const legFloor = Number(state.r90_min_leg_floor) || 0.868;
      mult = Math.pow(1.0 / Math.max(0.50, Math.min(0.99, legFloor)), legs);
      const chal = window.__lgbLastChallenge || {};
      const skimPct = Math.max(0, Math.min(50, Number(chal.vault_skim_pct ?? 20)));
      const vaultStart = Math.max(1, Number(chal.vault_start_step || 3));
      let bank = s;
      let vaulted = 0;
      for (let st = 1; st <= steps; st++) {
        const netProfit = bank * (mult - 1.0);
        const skim = (st >= vaultStart && skimPct > 0 && st < steps) ? (netProfit * (skimPct / 100.0)) : 0;
        vaulted += skim;
        bank = bank + netProfit - skim;
      }
      const target = bank + vaulted;
      const roi = Math.round(((target - s) / s) * 100);
      const skimNote = skimPct > 0 ? ` · ${skimPct}% Skim @ Step ${vaultStart}+` : '';
      labelText = `Compounder (${steps} Steps · ${legs} Legs @ ${mult.toFixed(2)}x/step${skimNote})`;
      const caption = document.getElementById('lgb-modal-formula-caption');
      const payout = document.getElementById('lgb-modal-payout-preview');
      const roiEl = document.getElementById('lgb-modal-roi-preview');
      if (caption) caption.textContent = labelText;
      if (payout) payout.textContent = '$' + Number(target).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2});
      if (roiEl) roiEl.textContent = `+${roi.toLocaleString()}% ROI`;
      return;
    } else {
      const price = Number(state.target_odds) || 0.53;
      mult = 1.0 / Math.max(0.01, price);
      steps = Math.max(5, Math.min(10, Number(state.target_steps) || 10));
      labelText = `Core Ladder (${steps} Steps · ${mult.toFixed(2)}x/step)`;
    }

    const target = s * Math.pow(mult, steps);
    const roi = Math.round(((target - s) / s) * 100);

    const caption = document.getElementById('lgb-modal-formula-caption');
    const payout = document.getElementById('lgb-modal-payout-preview');
    const roiEl = document.getElementById('lgb-modal-roi-preview');

    if (caption) caption.textContent = labelText;
    if (payout) payout.textContent = '$' + Number(target).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2});
    if (roiEl) roiEl.textContent = `+${roi.toLocaleString()}% ROI`;
  }

  window.toggleLadderModalAutoCard = function() {
    window.__ladderModalState.auto_rollover = !window.__ladderModalState.auto_rollover;
    syncLadderModalToggles();
  };

  window.toggleLadderModalEnabledCard = function() {
    window.__ladderModalState.is_enabled = !window.__ladderModalState.is_enabled;
    syncLadderModalToggles();
  };

  function syncLadderModalToggles() {
    const autoCard = document.getElementById('lgb-opt-auto-card');
    const autoStatus = document.getElementById('lgb-opt-auto-status');
    const enCard = document.getElementById('lgb-opt-enabled-card');
    const enStatus = document.getElementById('lgb-opt-enabled-status');

    if (autoCard && autoStatus) {
      if (window.__ladderModalState.auto_rollover) {
        autoCard.classList.add('active');
        autoStatus.textContent = 'ACTIVE';
        autoStatus.className = 'lgb-chip won';
      } else {
        autoCard.classList.remove('active');
        autoStatus.textContent = 'OFF';
        autoStatus.className = 'lgb-chip';
      }
    }

    if (enCard && enStatus) {
      if (window.__ladderModalState.is_enabled) {
        enCard.classList.add('active');
        enStatus.textContent = 'ENABLED';
        enStatus.className = 'lgb-chip won';
      } else {
        enCard.classList.remove('active');
        enStatus.textContent = 'PAUSED';
        enStatus.className = 'lgb-chip';
      }
    }
  }

  window.toggleLadderModalLeague = function(el) {
    const league = el.getAttribute('data-league');
    if (!league) return;
    const set = new Set(window.__ladderModalState.active_leagues || []);
    if (el.classList.contains('active') && set.size <= 1) {
      if (typeof showToast === 'function') showToast('Keep at least 1 league enabled for Core Ladder.', 'warning');
      return;
    }
    el.classList.toggle('active');
    if (el.classList.contains('active')) set.add(league);
    else set.delete(league);
    window.__ladderModalState.active_leagues = Array.from(set);
  };

  function syncLadderModalLeagues() {
    const chips = document.querySelectorAll('#lgb-modal-league-chips .lgb-modal-chip');
    const lgs = window.__ladderModalState.active_leagues || ['NBA', 'NHL', 'NCAAF', 'NFL', 'SOC'];
    chips.forEach(c => {
      const lg = c.getAttribute('data-league');
      if (lgs.includes(lg)) c.classList.add('active');
      else c.classList.remove('active');
    });
  }

  window.toggleLadderModalMarketType = function(el) {
    const mtype = el.getAttribute('data-mtype');
    if (!mtype) return;
    const set = new Set(window.__ladderModalState.market_types || []);
    if (el.classList.contains('active') && set.size <= 1) {
      if (typeof showToast === 'function') showToast('Keep at least 1 prop type enabled for Core Ladder.', 'warning');
      return;
    }
    el.classList.toggle('active');
    if (el.classList.contains('active')) set.add(mtype);
    else set.delete(mtype);
    window.__ladderModalState.market_types = Array.from(set);
  };

  function syncLadderModalMarketTypes() {
    const chips = document.querySelectorAll('#lgb-modal-mtype-chips .lgb-modal-chip');
    const mts = window.__ladderModalState.market_types || ['MONEYLINE', 'SPREAD', 'TOTAL', 'PLAYER_PROP'];
    chips.forEach(c => {
      const mt = c.getAttribute('data-mtype');
      if (mts.includes(mt)) c.classList.add('active');
      else c.classList.remove('active');
    });
  }

  window.executeLadderModalAction = async function() {
    const state = window.__ladderModalState;
    const lType = String(state.ladder_type || window.__currentLadderType || 'STANDARD').toUpperCase();
    const isR90 = (lType === 'COMPOUNDER_100');
    const inputEl = document.getElementById('lgb-modal-stake-input');
    const stake = inputEl ? (parseFloat(inputEl.value) || 10.0) : (parseFloat(state.starting_stake) || 10.0);
    state.starting_stake = stake;

    const actionBtn = document.getElementById('lgb-modal-action-btn');
    if (isNaN(stake) || stake < 0.10 || stake > 10000.0) {
      const msg = 'Starting stake must be between $0.10 and $10,000.00';
      if (typeof showToast === 'function') showToast(msg, 'error');
      else alert(msg);
      return;
    }

    // Persist custom preferences to separate localStorage keys
    try {
      if (isR90) {
        localStorage.setItem('rollover_90_custom_config', JSON.stringify({
          r90_legs_per_step: state.r90_legs_per_step,
          r90_min_leg_floor: state.r90_min_leg_floor,
          r90_target_steps: state.r90_target_steps,
          r90_guards: state.r90_guards
        }));
      } else {
        localStorage.setItem('core_ladder_custom_config', JSON.stringify({
          legs_per_step: state.legs_per_step,
          target_odds: state.target_odds,
          target_steps: Math.max(5, Math.min(10, parseInt(state.target_steps) || 10)),
          active_leagues: state.active_leagues,
          market_types: state.market_types
        }));
      }
    } catch (_) {}

    const origText = actionBtn ? actionBtn.innerHTML : '';
    if (actionBtn) {
      actionBtn.disabled = true;
      actionBtn.innerHTML = '<span>⏳ Applying…</span>';
    }

    try {
      const uid = window.currentUserId || 7;
      const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
      const headers = {
        'Content-Type': 'application/json',
        ...(token ? { 'Authorization': `Bearer ${token}` } : {})
      };

      const customPayload = isR90 ? {
        target_steps: state.r90_target_steps
      } : {
        legs_per_step: state.legs_per_step,
        target_odds: state.target_odds,
        target_steps: Math.max(5, Math.min(10, parseInt(state.target_steps) || 10)),
        active_leagues: state.active_leagues,
        market_types: state.market_types
      };
      const ladderName = isR90 ? '100% Compounder' : 'Core Ladder';
      if (state.mode === 'reset') {
        const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/reset?ladder_type=${lType}&starting_stake=${stake}&auto_rollover=${state.auto_rollover}&is_enabled=${state.is_enabled}&user_id=${uid}`, {
          method: 'POST',
          headers,
          body: JSON.stringify({
            starting_stake: stake,
            ladder_type: lType,
            auto_rollover: state.auto_rollover,
            is_enabled: state.is_enabled,
            user_id: uid,
            preserve_active: true,
            custom_config: customPayload
          })
        });
        const data = await res.json();
        if (data.status === 'ok') {
          if (typeof showToast === 'function') showToast(`${ladderName} reset to Step 1 with $${stake.toFixed(2)} bankroll!`, 'success');
        } else {
          throw new Error(data.detail || data.message || 'Reset failed');
        }
      } else {
        const resStart = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/start?ladder_type=${lType}&starting_stake=${stake}&auto_rollover=${state.auto_rollover}&is_enabled=${state.is_enabled}&user_id=${uid}`, {
          method: 'POST',
          headers,
          body: JSON.stringify({
            starting_stake: stake,
            ladder_type: lType,
            auto_rollover: state.auto_rollover,
            is_enabled: state.is_enabled,
            user_id: uid,
            preserve_active: true,
            custom_config: customPayload
          })
        });
        const startData = await resStart.json();
        if (!resStart.ok || (startData && startData.status && startData.status !== 'ok')) {
          throw new Error((startData && (startData.detail || startData.message)) || 'Save failed');
        }

        if (typeof showToast === 'function') {
          if (isR90) {
            showToast(`100% Compounder customized: ${state.r90_legs_per_step} legs @ ${Math.round(state.r90_min_leg_floor*100)}¢+ floor (${state.r90_target_steps} steps, $${stake.toFixed(2)} stake)!`, 'success');
          } else {
            showToast(`Core Ladder customized: ${state.legs_per_step} legs/step @ ${(state.target_odds*100).toFixed(0)}¢ ($${stake.toFixed(2)} stake)!`, 'success');
          }
        }
      }

      window.__currentLadderType = lType;
      try {
        localStorage.removeItem(`${LADDER_CACHE_KEY}_${lType}`);
        localStorage.removeItem(`sports_ladder_cache_${lType}`);
        localStorage.removeItem('sports_ladder_roadmap');
      } catch (_) {}
      if (isR90) {
        window.__rollover90Data = null;
      } else {
        window.__ladderData = null;
      }
      closeLadderCustomizerModal();
      await loadSportsLadder(true);
    } catch (err) {
      console.error('[LadderModal] Action failed:', err);
      if (typeof showToast === 'function') showToast(`Error: ${err.message}`, 'error');
      else alert(`Error: ${err.message}`);
    } finally {
      if (actionBtn) {
        actionBtn.disabled = false;
        actionBtn.innerHTML = origText;
      }
    }
  };
  window.__ladderSwapState = { step_number: 1, old_ticker: '', ladder_type: 'STANDARD', candidates: [] };
window.openLadderLegSwapModal = async function(stepNumber, oldTicker, ladderType) {
    window.__ladderSwapState.step_number = stepNumber;
    window.__ladderSwapState.old_ticker = oldTicker;
    window.__ladderSwapState.ladder_type = ladderType || window.__currentLadderType || 'STANDARD';

    const modal = document.getElementById('ladder-leg-swap-modal');
    const listEl = document.getElementById('ladder-swap-cand-list');
    const loadingEl = document.getElementById('ladder-swap-loading');
    const errorEl = document.getElementById('ladder-swap-error');

    if (!modal) return;
    modal.classList.add('open');
    if (listEl) listEl.innerHTML = '';
    if (errorEl) { errorEl.style.display = 'none'; errorEl.textContent = ''; }
    if (loadingEl) loadingEl.style.display = 'flex';

    try {
      const uid = window.currentUserId || 7;
      const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
      const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
      const url = (window.API_BASE_URL || '') + `/api/engine/sports/ladder/candidates?step_number=${stepNumber}&ladder_type=${encodeURIComponent(window.__ladderSwapState.ladder_type)}&current_ticker=${encodeURIComponent(oldTicker)}&user_id=${uid}`;
      const res = await fetch(url, { headers });
      const data = await res.json();
      if (loadingEl) loadingEl.style.display = 'none';
      if (!res.ok || data.status !== 'ok') {
        throw new Error(data.detail || data.message || 'Failed to load alternate candidates');
      }

      const cands = data.candidates || [];
      window.__ladderSwapState.candidates = cands;

      const isR90 = (window.__ladderSwapState.ladder_type === 'COMPOUNDER_100');
      const r90FloorCents = Math.round(((window.__rollover90Data && window.__rollover90Data.custom_config && window.__rollover90Data.custom_config.min_leg_floor) || window.__ladderModalState.r90_min_leg_floor || 0.88) * 100);
      const descEl = document.getElementById('ladder-swap-modal-desc');
      if (descEl) {
        descEl.textContent = isR90
          ? `Select an alternate vetted candidate from today's heavy-favorite pool (${r90FloorCents}¢–95¢ corridor, ≥75% AI confidence, high hit rate). Choosing a leg automatically recalculates step odds and potential payout.`
          : "Select an alternate vetted candidate from today's non-overlapping slate (70¢–75¢ corridor, ≥75% AI confidence, high hit rate). Choosing a leg automatically recalculates step odds and potential payout.";
      }

      if (!cands.length) {
        if (listEl) listEl.innerHTML = `<div style="padding:20px;text-align:center;color:var(--mut);font-size:12px">No alternate vetted candidates currently meet the strict ${isR90 ? `${r90FloorCents}¢–95¢` : '70¢–75¢'} corridor criteria for this window.</div>`;
        return;
      }

      if (listEl) {
        listEl.innerHTML = cands.map((c, idx) => {
          const side = (c.side || 'YES').toUpperCase();
          const price = Number(c.price || 0.75).toFixed(2);
          const odds = c.odds_pct || Math.round(Number(c.price || 0.75) * 100);
          const conf = c.confidence ? Math.round(c.confidence) : 75;
          const hist = c.historical_hit_rate ? Math.round(c.historical_hit_rate) : 75;
          const tagStyle = isR90 ? 'color:#6ee7b7;background:rgba(16,185,129,0.1);border:1px solid rgba(16,185,129,0.25)' : 'color:var(--acc2);background:rgba(34,211,238,0.1);border:1px solid rgba(34,211,238,0.25)';
          const oddsStyle = isR90 ? 'color:#fff;background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.3)' : 'color:#fff;background:rgba(34,211,238,0.15);border:1px solid rgba(34,211,238,0.3)';
          const btnStyle = isR90 ? 'background:#10b981;color:#0b111c;font-weight:900' : 'background:#22d3ee;color:#0b111c;font-weight:900';
          const kick = c.kickoff_display ? (c.kickoff_display.split(', ')[1] || c.kickoff_display) : (c.start_time ? tm(c.start_time) : '');

          return `
          <div class="lgb-swap-cand-item" onclick="confirmLadderLegSwap(${idx})">
            <div style="display:flex;align-items:flex-start;gap:10px;min-width:0;flex:1">
              <span style="font-size:16px;line-height:1;margin-top:2px">${ic(c.sport)}</span>
              <div style="display:flex;flex-direction:column;gap:3px;min-width:0">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
                  <span style="font-size:9.5px;font-weight:900;${tagStyle};padding:1px 5px;border-radius:4px">${esc(c.sport)}</span>
                  <span style="font-size:12.5px;font-weight:800;color:#f8fafc">${esc(c.matchup)}</span>
                  ${kick ? `<span style="font-size:9.5px;color:var(--mut);font-family:monospace">⏰ ${esc(kick)}</span>` : ''}
                </div>
                <div style="display:flex;align-items:center;gap:6px;font-size:11px;flex-wrap:wrap">
                  <span class="lgb-pick-pill ${side === 'NO' ? 'no' : 'yes'}">${side}</span>
                  <span style="color:#e2e8f0;font-weight:700">${esc(lgbLegPickText(c))}</span>
                  <span style="color:var(--mut)">(@ $${price})</span>
                  <span style="color:${isR90 ? '#6ee7b7' : '#67e8f9'};font-weight:800">• ⚡ ${hist}% Hit Rate</span>
                  <span style="color:#34d399;font-weight:800">• 🎯 ${conf}% AI Conf</span>
                </div>
              </div>
            </div>
            <div style="text-align:right;flex-shrink:0;display:flex;flex-direction:column;align-items:flex-end;gap:4px">
              <span class="tn" style="font-size:11.5px;font-weight:900;${oddsStyle};padding:3px 8px;border-radius:6px">${odds}% ($${price})</span>
              <button type="button" class="lgb-swap-btn" style="${btnStyle}">Select Leg</button>
            </div>
          </div>`;
        }).join('');
      }
    } catch (err) {
      if (loadingEl) loadingEl.style.display = 'none';
      if (errorEl) {
        errorEl.textContent = 'Error: ' + err.message;
        errorEl.style.display = 'block';
      }
    }
  };

  window.closeLadderLegSwapModal = function() {
    const modal = document.getElementById('ladder-leg-swap-modal');
    if (modal) modal.classList.remove('open');
  };

  window.confirmLadderLegSwap = async function(candIndex) {
    const cand = (window.__ladderSwapState.candidates || [])[candIndex];
    if (!cand) return;

    const modal = document.getElementById('ladder-leg-swap-modal');
    const loadingEl = document.getElementById('ladder-swap-loading');
    const errorEl = document.getElementById('ladder-swap-error');

    if (loadingEl) {
      loadingEl.style.display = 'flex';
      loadingEl.querySelector('span') && (loadingEl.querySelector('span').textContent = 'Swapping leg in database...');
    }

    try {
      const uid = window.currentUserId || 7;
      const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
      const lType = window.__ladderSwapState.ladder_type || window.__currentLadderType || 'STANDARD';
      const payload = {
        step_number: window.__ladderSwapState.step_number,
        old_ticker: window.__ladderSwapState.old_ticker,
        new_leg: cand,
        ladder_type: lType,
        user_id: uid
      };

      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/swap_leg?user_id=${uid}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { 'Authorization': `Bearer ${token}` } : {})
        },
        body: JSON.stringify(payload)
      });
      const data = await res.json();

      if (!res.ok || data.status !== 'ok') {
        throw new Error(data.detail || data.message || 'Failed to swap leg');
      }

      try {
        localStorage.removeItem(`${LADDER_CACHE_KEY}_${lType}`);
        localStorage.removeItem(`sports_ladder_cache_${lType}`);
        localStorage.removeItem('sports_ladder_roadmap');
      } catch (_) {}
      if (lType === 'COMPOUNDER_100') window.__rollover90Data = null;
      else window.__ladderData = null;

      closeLadderLegSwapModal();
      if (typeof showToast === 'function') showToast('Leg replaced successfully! Payout and combined odds recalculated.', 'success');

      // Refresh ladder state immediately
      if (typeof loadSportsLadder === 'function') {
        await loadSportsLadder(true);
      }
    } catch (err) {
      if (loadingEl) loadingEl.style.display = 'none';
      if (errorEl) {
        errorEl.textContent = 'Swap Error: ' + err.message;
        errorEl.style.display = 'block';
      }
    }
  };

  window.cycleLadderVaultSkim = async function(lt, currentSkim, startStep) {
    const tiers = [0, 15, 20, 25];
    const curVal = Math.round(Number(currentSkim || 0));
    const idx = tiers.indexOf(curVal);
    const nextSkim = tiers[(idx + 1) % tiers.length];
    const vStart = Math.max(1, Number(startStep || 3));
    try {
      const uid = window.currentUserId || 7;
      const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
      const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/vault-config?ladder_type=${encodeURIComponent(lt)}&vault_skim_pct=${nextSkim}&vault_start_step=${vStart}&user_id=${uid}`, { method: 'POST', headers });
      const data = await res.json();
      if (data && data.status === 'ok') {
        const activeData = (lt === 'COMPOUNDER_100') ? window.__rollover90Data : window.__ladderData;
        if (activeData && activeData.challenge) {
          activeData.challenge.vault_skim_pct = nextSkim;
          activeData.challenge.vault_start_step = vStart;
          if (typeof renderLadderGameBoard === 'function') renderLadderGameBoard(activeData);
        }
        if (typeof showToast === 'function') {
          showToast(nextSkim > 0 ? `🔒 Profit Vault Ratchet: ${nextSkim}% skim active (Step ${vStart}+)` : 'Profit Vault Ratchet: OFF (100% full compounding)', 'info');
        }
      }
    } catch (e) {
      console.error('[Vault] Failed to update vault config:', e);
    }
  };

  window.setDonWager = async function(amount) {
    const w = Math.max(0.10, Math.min(10000, parseFloat(amount) || 10));
    const uid = window.currentUserId || 7;
    const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
    try {
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/double-or-nothing/config?user_id=${uid}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { 'Authorization': `Bearer ${token}` } : {})
        },
        body: JSON.stringify({ user_id: uid, wager: w })
      });
      if (res.ok) {
        const d = await res.json();
        window.__donData = d;
        try { localStorage.setItem('double_or_nothing_cache', JSON.stringify(d)); } catch (_) {}
        window.renderDoubleOrNothingBoard(d);
        if (typeof window.syncSportsUniverseBar === 'function') window.syncSportsUniverseBar();
        if (typeof showToast === 'function') showToast(`Double or Nothing wager set to $${w.toFixed(2)}`, 'success');
      }
    } catch (e) {
      console.error('[DoubleOrNothing] Set wager error:', e);
    }
  };

  window.refreshDonTicket = async function() {
    const uid = window.currentUserId || 7;
    const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
    const btn = document.getElementById('don-refresh-btn');
    if (btn) { btn.disabled = true; btn.textContent = '⏳ Scanning…'; }
    try {
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/double-or-nothing/refresh?user_id=${uid}`, {
        method: 'POST',
        headers: token ? { 'Authorization': `Bearer ${token}` } : {}
      });
      if (res.ok) {
        const d = await res.json();
        window.__donData = d;
        try { localStorage.setItem('double_or_nothing_cache', JSON.stringify(d)); } catch (_) {}
        window.renderDoubleOrNothingBoard(d);
        if (typeof window.syncSportsUniverseBar === 'function') window.syncSportsUniverseBar();
      }
    } catch (e) {
      console.error('[DoubleOrNothing] Refresh error:', e);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '↻ Refresh Top 6'; }
    }
  };

  window.executeDonTrade = async function() {
    const data = window.__donData || {};
    const t = data.current_trade || {};
    const wager = Number(t.wager || data.default_wager || 10);
    const payout = Number(t.projected_payout || (wager * 2));
    if (!confirm(`Place Double or Nothing 6-leg trade for $${wager.toFixed(2)} → $${payout.toFixed(2)}?`)) return;
    const btn = document.getElementById('don-play-btn');
    if (btn) { btn.disabled = true; btn.innerHTML = '⏳ <span>Submitting…</span>'; }
    try {
      const uid = window.currentUserId || 7;
      const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
      const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/double-or-nothing/execute?user_id=${uid}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { 'Authorization': `Bearer ${token}` } : {})
        },
        body: JSON.stringify({ user_id: uid, wager })
      });
      const out = await res.json();
      if (out.status === 'ok' || out.combo_executed) {
        if (typeof showToast === 'function') showToast(`Double or Nothing deployed! ($${wager.toFixed(2)} → $${payout.toFixed(2)})`, 'success');
        if (typeof loadSportsLadder === 'function') await loadSportsLadder(true);
      } else {
        const msg = out.message || out.detail || out.error || 'Execution failed';
        if (typeof showToast === 'function') showToast(`Double or Nothing error: ${msg}`, 'error');
        else alert('Error: ' + msg);
        if (btn) { btn.disabled = false; btn.innerHTML = `♠️ <span>Double It (${$2(wager)} → ${$2(payout)})</span>`; }
      }
    } catch (e) {
      console.error('[DoubleOrNothing] Execute error:', e);
      if (typeof showToast === 'function') showToast(`Network error: ${e.message}`, 'error');
      if (btn) { btn.disabled = false; btn.innerHTML = `♠️ <span>Double It (${$2(wager)} → ${$2(payout)})</span>`; }
    }
  };

  window.renderDoubleOrNothingBoard = function(data) {
    const top = document.getElementById('lgb-top');
    const bot = document.getElementById('lgb-bottom');
    if (!top || !data) return;
    window.__donData = data;
    if (typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('DOUBLE_OR_NOTHING')) {
      const fb = typeof window.getFirstVisibleLadderTab === 'function' ? window.getFirstVisibleLadderTab() : null;
      if (fb && fb !== 'DOUBLE_OR_NOTHING' && typeof window.switchLadderType === 'function') {
        window.switchLadderType(fb);
      } else if (typeof window.applySportsLadderTabVisibility === 'function') {
        window.applySportsLadderTabVisibility();
      }
      return;
    }

    const t = data.current_trade || null;
    const legs = (t && t.legs) ? t.legs : [];
    const wager = Number((t && t.wager) || data.default_wager || 10);
    const payout = Number((t && t.projected_payout) || (wager * 2));
    const roiPct = Number((t && t.net_roi_pct) || (wager > 0 ? Math.round(((payout - wager) / wager) * 100) : 100));
    const combProb = legs.length ? legs.reduce((a, l) => a * Number(l.price || 1), 1) : Number((t && t.combined_price) || 0.47);
    const isActive = Boolean(t && t.status === 'ACTIVE');
    const stats = data.stats || { wins: 0, losses: 0, net_pnl: 0 };
    const history = data.history || [];

    const activeInput = document.activeElement;
    if (activeInput && activeInput.id === 'don-custom-wager-input' && top.querySelector('.lgb.don')) {
      return;
    }
    const donSig = JSON.stringify([wager, payout, roiPct, isActive, stats.wins, stats.losses, stats.net_pnl, t && t.est_contracts, legs.map(l => [l.ticker, l.side, l.price, l.live_price, l.is_hit, l.floor_hit, l.game_status, l.clock])]);
    if (top.querySelector('.lgb.don') && window.__donRenderSig === donSig) {
      if (typeof window.syncLgbViewportFit === 'function') window.syncLgbViewportFit();
      return;
    }
    const isFreshDon = !top.querySelector('.lgb.don');
    window.__donRenderSig = donSig;
    window.__lgbRenderSig = null;

    const visCount = typeof window.getVisibleLadderTabsCount === 'function' ? window.getVisibleLadderTabsCount() : 4;
    const hideStd = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('STANDARD');
    const hideShd = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('SHADOW_INCOME');
    const hideR90 = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('COMPOUNDER_100');
    const hideDon = typeof window.isLadderTabVisible === 'function' && !window.isLadderTabVisible('DOUBLE_OR_NOTHING');

    const presets = [5, 10, 25, 50, 100];
    const wagerChipsHtml = !isActive ? `
      <div class="lgb-don-wager-row">
        <div class="lgb-don-chips">
          ${presets.map(p => `<button type="button" class="lgb-don-chip c${p} ${Math.abs(wager - p) < 0.01 ? 'active' : ''}" onclick="setDonWager(${p})" title="Bet $${p}">$${p}</button>`).join('')}
        </div>
        <div style="display:flex;align-items:center;gap:4px;margin-left:auto">
          <input id="don-custom-wager-input" type="number" min="0.10" max="10000" step="0.10" value="${wager < 10 ? wager.toFixed(2) : wager.toFixed(0)}" style="width:56px;padding:2px 6px;border-radius:6px;background:rgba(0,0,0,0.45);border:1px solid rgba(245,197,66,0.35);color:#fde68a;font-size:10.5px;font-family:monospace;font-weight:800;text-align:right">
          <button type="button" onclick="setDonWager(document.getElementById('don-custom-wager-input').value)" style="padding:2px 8px;border-radius:6px;font-size:10px;font-weight:800;background:rgba(245,197,66,0.16);color:#fde047;border:1px solid rgba(245,197,66,0.45);cursor:pointer">Set</button>
        </div>
      </div>` : '';

    const playBtn = isActive
      ? `<button type="button" class="lgb-ctrl-btn act live" disabled>● <span>In Play (${$2(wager)} → ${$2(payout)})</span></button>`
      : (legs.length === 6
        ? `<button id="don-play-btn" type="button" class="lgb-ctrl-btn act btn-sheen" onclick="executeDonTrade()">♠️ <span>Double It · ${$2(wager)} → ${$2(payout)}</span></button>`
        : `<button type="button" class="lgb-ctrl-btn act" disabled><span>Need 6 Clean Legs</span></button>`);

    const donSuits = ['♠', '♥', '♦', '♣', '♠', '♦'];
    const vegasRailHtml = `<div class="lgb-don-vegas-rail" aria-hidden="true"></div>`;
    top.innerHTML = `<div class="lgb don ${isFreshDon ? 'don-dealing' : ''}">
      <div class="lgb-seg ${visCount <= 1 ? 'lgb-hidden' : ''}" id="lgb-main-tab-seg" data-vis-count="${visCount}">
        <button type="button" data-ladder-tab="STANDARD" class="${hideStd?'lgb-hidden':''}" onclick="switchLadderType('STANDARD')">🛡️ Core Ladder <small>10-Step</small></button>
        <button type="button" data-ladder-tab="SHADOW_INCOME" class="${hideShd?'lgb-hidden':''}" onclick="switchLadderType('SHADOW_INCOME')">⚡ Daily Singles <small>Straight Bets</small></button>
        <button type="button" data-ladder-tab="COMPOUNDER_100" class="${hideR90?'lgb-hidden':''}" onclick="switchLadderType('COMPOUNDER_100')">🔥 Compounder <small>15-Step · 100%+</small></button>
        <button type="button" data-ladder-tab="DOUBLE_OR_NOTHING" class="on d ${hideDon?'lgb-hidden':''}" onclick="switchLadderType('DOUBLE_OR_NOTHING')">💎 Double or Nothing <small>6-Leg · 2×</small></button>
      </div>
      ${vegasRailHtml}

      <div class="lgb-card lgb-hud">
        <div class="lgb-row lgb-between">
          <span class="lgb-lvl" style="color:#f5c542;text-shadow:0 0 10px rgba(245,197,66,0.35)">♦ DOUBLE OR NOTHING · HIGH ROLLER</span>
          <div class="lgb-hud-actions">
            <span class="lgb-chip" style="background:rgba(16,185,129,0.16);color:#6ee7b7;border-color:rgba(16,185,129,0.4)">${stats.wins}W-${stats.losses}L · ${stats.net_pnl >= 0 ? '+' : ''}${$2(stats.net_pnl)}</span>
            ${!isActive ? `<button id="don-refresh-btn" type="button" class="lgb-action-pill cfg" style="border-color:rgba(245,197,66,0.45);background:rgba(245,197,66,0.12);color:#fde68a" onclick="refreshDonTicket()">↻ Re-Deal</button>` : ''}
          </div>
        </div>

        <div class="lgb-flow">
          <div class="lgb-flow-left">
            <div class="lgb-flow-col">
              <span class="lgb-flow-lbl">Table Stake</span>
              <span class="lgb-flow-val wager tn">${$2(wager)}</span>
            </div>
            <div class="lgb-flow-arrow">
              <span class="lgb-flow-lbl" style="visibility:hidden">&nbsp;</span>
              <span class="lgb-flow-val arrow" style="color:#f5c542">→</span>
            </div>
            <div class="lgb-flow-col">
              <span class="lgb-flow-lbl">${isActive ? 'Target Payout' : '2× House Payout'}</span>
              <div style="display:flex;align-items:baseline;gap:6px">
                <span class="lgb-flow-val payout tn" style="color:#fde047;text-shadow:0 0 10px rgba(250,204,21,0.35)">${$2(payout)}</span>
                <span class="lgb-profit-chip" style="background:linear-gradient(135deg,rgba(245,197,66,0.25),rgba(16,185,129,0.25));border-color:rgba(245,197,66,0.5);color:#fef08a">+${Math.round(roiPct)}% NET</span>
              </div>
            </div>
          </div>
          <div class="lgb-flow-right">
            <span class="lgb-flow-lbl">Contracts</span>
            <span class="lgb-flow-val target tn">${Number((t && t.est_contracts) || Math.floor(wager / Math.max(0.01, combProb)))}×</span>
          </div>
        </div>

        <div class="lgb-sub">
          <span>6 vetted picks (85¢–93¢) · 100%+ ROI · Flat table reset</span>
        </div>
        ${wagerChipsHtml}
      </div>

      <div class="lgb-card lgb-mt" style="overflow:hidden">
        <div class="lgb-meter"><div style="flex:1"><div class="lgb-lbl">6-Card All-Hit Probability</div><div class="lgb-prob" style="margin-top:3px;height:4px"><i style="width:${Math.round(combProb*100)}%"></i></div></div><span class="pc tn">${Math.round(combProb*100)}%</span></div>
        ${legs.length ? `<div class="lgb-legs-wrap"><div class="lgb-boxed-legs">${legs.map((l, idx) => renderBoxedLegCard(l, Boolean(l.is_hit || l.floor_hit), { suit: donSuits[idx % donSuits.length] })).join('')}</div></div>` : '<div class="lgb-empty" style="padding:20px;text-align:center;color:#94a3b8;font-size:12px">No qualifying 6-leg 100%+ ROI slate open right now — tap ↻ Re-Deal later.</div>'}
      </div>

      <div class="lgb-actions-row">
        ${playBtn}
      </div>
    </div>`;

    if (bot) bot.innerHTML = '';
    if (typeof window.applySportsLadderTabVisibility === 'function') {
      window.applySportsLadderTabVisibility();
    }
    if (typeof window.syncLgbViewportFit === 'function') {
      window.syncLgbViewportFit();
      requestAnimationFrame(window.syncLgbViewportFit);
    }
    if (!window.__lgbFitBound && typeof window.syncLgbViewportFit === 'function') {
      window.__lgbFitBound = true;
      window.addEventListener('resize', window.syncLgbViewportFit, { passive: true });
    }
  };
  // Immediate boot render as soon as sports_ladder_board.js finishes loading (eliminates 10s interval wait!)
  try {
    const _isSpNow = (window.currentUniverse === 'SPORTS') ||
      (localStorage.getItem('preferred_universe') === 'SPORTS') ||
      (localStorage.getItem('selected_universe') === 'SPORTS');
    if (_isSpNow && typeof window.loadSportsLadder === 'function') {
      window.loadSportsLadder(false);
    }
  } catch (_) {}
  // ---------------------------------------------------------------------------------------------
  // Dec 15: Core Ladder "Customize" modal redesign (visual only - every id / handler is unchanged).
  // Scoped to the Core sheet (no .r90 / .spd / .shd class) so the Compounder / Singles modals keep their look.
  // Roll back by deleting this block.
  // ---------------------------------------------------------------------------------------------
  (function initCoreModalRedesign() {
    if (window.__coreModalRedesign) return;
    window.__coreModalRedesign = true;
    const S = '#ladder-modal-sheet:not(.r90):not(.spd):not(.shd)';
    const css = `
${S}{--cm-acc:#22d3ee;--cm-acc2:#67e8f9;--cm-accbg:rgba(34,211,238,.12);--cm-accbd:rgba(34,211,238,.5);--cm-card:rgba(255,255,255,.028);--cm-line:rgba(255,255,255,.075);--cm-mut:#8b9ab0;
 max-width:580px !important;border-radius:26px !important;background:linear-gradient(180deg,#0f1828 0%,#0a101c 100%) !important;border:1px solid rgba(148,163,184,.16) !important;
 box-shadow:0 34px 90px rgba(0,0,0,.78),0 0 0 1px rgba(34,211,238,.16),0 0 80px -28px rgba(34,211,238,.45) !important;overflow:hidden !important}
${S} .lgb-modal-head{padding:18px 22px !important;background:linear-gradient(135deg,rgba(34,211,238,.14),rgba(99,102,241,.08) 60%,rgba(15,24,40,0)) !important;border-bottom:1px solid var(--cm-line) !important}
${S} #lgb-modal-icon{width:42px;height:42px;display:inline-flex;align-items:center;justify-content:center;border-radius:13px;font-size:20px !important;
 background:linear-gradient(145deg,rgba(34,211,238,.28),rgba(99,102,241,.2));border:1px solid rgba(103,232,249,.45);box-shadow:0 0 22px -4px rgba(34,211,238,.6),inset 0 1px 0 rgba(255,255,255,.18)}
${S} #lgb-modal-heading{font-size:15px !important;letter-spacing:.06em !important;color:#e0f7ff !important}
${S} #lgb-modal-steps-badge{font-size:9.5px !important;padding:3px 9px !important;border-radius:999px !important;background:var(--cm-accbg) !important;border:1px solid var(--cm-accbd) !important;color:var(--cm-acc2) !important}
${S} #lgb-modal-subheading{font-size:11px !important;color:var(--cm-mut) !important;font-weight:600 !important}
${S} .lgb-modal-close{width:34px !important;height:34px !important;border-radius:50% !important;background:rgba(255,255,255,.05) !important;border:1px solid var(--cm-line) !important}
${S} .lgb-modal-body{padding:18px 22px 22px !important;gap:14px !important;background:transparent !important;scrollbar-width:thin;scrollbar-color:rgba(148,163,184,.3) transparent}
${S} #lgb-core-custom-sections{gap:14px !important}
${S} .lgb-modal-sec{background:var(--cm-card) !important;border:1px solid var(--cm-line) !important;border-radius:18px !important;padding:15px 16px 16px !important;gap:12px !important}
${S} .lgb-modal-label{font-size:11px !important;letter-spacing:.11em !important;color:#a8b5c8 !important;font-weight:800 !important}
${S} .lgb-modal-label > span:last-child:not(:first-child):not(.lgb-chip){color:var(--cm-mut) !important;font-weight:600 !important;letter-spacing:.02em !important;text-transform:none !important;font-size:11px !important}
${S} .lgb-chip{font-size:10px !important;padding:4px 10px !important;letter-spacing:.05em !important;background:var(--cm-accbg) !important;border:1px solid rgba(34,211,238,.35) !important;color:var(--cm-acc2) !important}
${S} .lgb-modal-presets{grid-template-columns:repeat(6,1fr) !important;gap:8px !important}
${S} .lgb-modal-preset-btn{padding:11px 0 !important;border-radius:12px !important;background:rgba(255,255,255,.04) !important;border:1px solid var(--cm-line) !important;color:#cbd5e1 !important;font-size:13px !important;font-weight:800 !important;font-variant-numeric:tabular-nums;transition:all .15s !important}
${S} .lgb-modal-preset-btn.active{background:linear-gradient(180deg,rgba(34,211,238,.28),rgba(34,211,238,.12)) !important;border-color:var(--cm-acc) !important;color:#ecfeff !important;box-shadow:0 0 18px -4px rgba(34,211,238,.65) !important}
${S} .lgb-modal-input-wrap{display:flex !important;align-items:center !important;gap:8px !important;height:54px !important;padding:0 16px !important;border-radius:14px !important;background:#060a13 !important;border:1px solid var(--cm-line) !important;transition:border-color .15s,box-shadow .15s}
${S} .lgb-modal-input-wrap:focus-within{border-color:var(--cm-acc) !important;box-shadow:0 0 0 3px rgba(34,211,238,.18) !important}
${S} .lgb-modal-input-wrap > span{font-size:20px !important;font-weight:800 !important;color:var(--cm-acc) !important}
${S} .lgb-modal-input-wrap input{flex:1;min-width:0;background:transparent !important;border:0 !important;outline:none !important;font-size:22px !important;font-weight:800 !important;color:#fff !important;font-family:ui-monospace,SFMono-Regular,Menlo,monospace !important;font-variant-numeric:tabular-nums}
/* legs per step */
${S} .grid:has(> #lgb-legs-btn-1){display:grid !important;grid-template-columns:repeat(4,minmax(0,1fr)) !important;gap:8px !important}
${S} [id^="lgb-legs-btn-"]{padding:12px 4px !important;border-radius:14px !important;background:rgba(255,255,255,.035) !important;border:1px solid var(--cm-line) !important;color:#cbd5e1 !important;font-size:13px !important;line-height:1.25 !important;transition:all .15s}
${S} [id^="lgb-legs-btn-"] span{display:block;margin-top:3px;font-size:10px !important;font-weight:600 !important;color:var(--cm-mut) !important;letter-spacing:.02em}
${S} [id^="lgb-legs-btn-"][class*="bg-cyan-500/20"]{background:linear-gradient(180deg,rgba(34,211,238,.26),rgba(34,211,238,.1)) !important;border-color:var(--cm-acc) !important;color:#ecfeff !important;box-shadow:0 0 20px -5px rgba(34,211,238,.7)}
${S} [id^="lgb-legs-btn-"][class*="bg-cyan-500/20"] span{color:var(--cm-acc2) !important}
/* steps */
${S} .grid:has(> #lgb-core-steps-btn-5){display:grid !important;grid-template-columns:repeat(6,minmax(0,1fr)) !important;gap:8px !important}
${S} [id^="lgb-core-steps-btn-"]{padding:10px 0 !important;border-radius:12px !important;background:rgba(255,255,255,.04) !important;border:1px solid var(--cm-line) !important;color:#cbd5e1 !important;font-size:13px !important;font-variant-numeric:tabular-nums;transition:all .15s}
${S} [id^="lgb-core-steps-btn-"][class*="bg-cyan-500/20"]{background:linear-gradient(180deg,rgba(34,211,238,.28),rgba(34,211,238,.12)) !important;border-color:var(--cm-acc) !important;color:#ecfeff !important;box-shadow:0 0 18px -4px rgba(34,211,238,.65)}
${S} #lgb-core-steps-input{width:60px !important;padding:10px 6px !important;border-radius:12px !important;background:#060a13 !important;border:1px solid var(--cm-line) !important;color:var(--cm-acc2) !important;font-size:13px !important}
${S} #lgb-core-steps-input:focus{border-color:var(--cm-acc) !important}
/* odds slider */
${S} #lgb-modal-odds-slider{-webkit-appearance:none;appearance:none;height:8px !important;border-radius:999px !important;outline:none;cursor:pointer;--fill:50%;
 background:linear-gradient(90deg,#22d3ee 0,#818cf8 var(--fill),rgba(255,255,255,.1) var(--fill)) !important}
${S} #lgb-modal-odds-slider::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:22px;height:22px;border-radius:50%;background:#fff;border:3px solid #22d3ee;box-shadow:0 2px 10px rgba(0,0,0,.6),0 0 16px rgba(34,211,238,.6);cursor:grab}
${S} #lgb-modal-odds-slider::-moz-range-thumb{width:18px;height:18px;border-radius:50%;background:#fff;border:3px solid #22d3ee;box-shadow:0 0 16px rgba(34,211,238,.6)}
${S} .flex:has(> #lgb-modal-odds-slider) > div{width:auto !important;min-width:104px;padding:9px 12px !important;border-radius:12px !important;background:#060a13 !important;border:1px solid var(--cm-line) !important}
${S} #lgb-modal-odds-input{font-size:14px !important}
${S} .flex.justify-between.font-mono{font-size:10.5px !important;color:var(--cm-mut) !important;font-family:inherit !important;margin-top:2px !important}
${S} .flex.justify-between.font-mono .text-cyan-400{color:var(--cm-acc2) !important;font-weight:700 !important}
/* filter chips */
${S} .lgb-modal-chips{display:flex !important;flex-wrap:wrap !important;gap:8px !important}
${S} .lgb-modal-chip{display:inline-flex !important;align-items:center;gap:7px;padding:8px 14px !important;border-radius:999px !important;background:rgba(255,255,255,.03) !important;border:1px solid var(--cm-line) !important;color:#94a3b8 !important;font-size:12px !important;font-weight:700 !important;letter-spacing:.01em !important;transition:all .15s;line-height:1}
${S} .lgb-modal-chip::before{content:"";width:7px;height:7px;border-radius:50%;background:#475569;transition:all .15s}
${S} .lgb-modal-chip.active{background:var(--cm-accbg) !important;border-color:var(--cm-accbd) !important;color:#cffafe !important}
${S} .lgb-modal-chip.active::before{background:var(--cm-acc);box-shadow:0 0 8px var(--cm-acc)}
/* forecast hero */
${S} .lgb-modal-forecast{display:flex !important;align-items:center !important;justify-content:space-between !important;gap:14px;padding:16px 18px !important;border-radius:18px !important;
 background:linear-gradient(135deg,rgba(34,211,238,.16),rgba(139,92,246,.14)) !important;border:1px solid rgba(129,140,248,.38) !important;box-shadow:0 10px 30px -14px rgba(99,102,241,.6),inset 0 1px 0 rgba(255,255,255,.08)}
${S} .lgb-modal-forecast .left,${S} .lgb-modal-forecast .right{display:flex !important;flex-direction:column !important;gap:4px !important;min-width:0}
${S} .lgb-modal-forecast .right{align-items:flex-end;text-align:right}
${S} .lgb-modal-forecast .ft{font-size:10.5px !important;font-weight:700 !important;letter-spacing:.06em;text-transform:uppercase;color:#a5b4fc !important}
${S} .lgb-modal-forecast .fv{font-size:28px !important;font-weight:900 !important;line-height:1.1;color:#fff !important;text-shadow:0 0 24px rgba(34,211,238,.45)}
${S} .lgb-modal-forecast .froi{font-size:13px !important;font-weight:800 !important;color:#34d399 !important}
/* execution option cards */
${S} .lgb-modal-options{display:grid !important;grid-template-columns:1fr 1fr !important;gap:10px !important}
${S} .lgb-modal-opt-card{padding:13px 14px !important;border-radius:14px !important;background:rgba(255,255,255,.03) !important;border:1px solid var(--cm-line) !important;transition:all .15s;display:flex;flex-direction:column;gap:7px}
${S} .lgb-modal-opt-card.active{background:rgba(34,211,238,.07) !important;border-color:rgba(34,211,238,.42) !important}
${S} .lgb-modal-opt-head{display:flex !important;align-items:center !important;justify-content:space-between !important;gap:8px;font-size:12.5px !important;font-weight:800 !important;color:#e2e8f0 !important}
${S} .lgb-modal-opt-desc{font-size:11px !important;line-height:1.45 !important;color:var(--cm-mut) !important}
/* footer */
${S} .lgb-modal-foot{padding:14px 22px 16px !important;gap:12px !important;background:rgba(7,11,19,.92) !important;border-top:1px solid var(--cm-line) !important;box-shadow:0 -10px 24px rgba(0,0,0,.35) !important}
${S} .lgb-modal-foot button{height:48px;padding:0 16px !important;border-radius:14px !important;font-size:13.5px !important;letter-spacing:.01em}
${S} .lgb-modal-foot .lgb-modal-btn-cancel{flex:0 0 32% !important;background:rgba(255,255,255,.05) !important;border:1px solid var(--cm-line) !important;color:#cbd5e1 !important}
${S} .lgb-modal-foot .lgb-modal-btn-save{background:linear-gradient(90deg,#22d3ee,#818cf8) !important;color:#04111c !important;box-shadow:0 8px 24px -6px rgba(34,211,238,.6) !important}
/* ---- fit-to-screen: never taller / wider than the viewport, body scrolls as the fallback ---- */
${S}{width:calc(100vw - 16px) !important;max-height:calc(100dvh - 16px) !important}
${S} .lgb-modal-body{overflow-x:hidden !important;min-width:0}
${S} .lgb-modal-sec,${S} .lgb-modal-forecast,${S} .lgb-modal-options>*{min-width:0}
${S} .lgb-modal-label{flex-wrap:wrap;gap:6px 10px}
${S} .lgb-modal-foot button{white-space:nowrap}
/* wide screens: two columns so every setting is on screen without scrolling */
@media (min-width:760px){
 ${S}{max-width:880px !important}
 ${S} .lgb-modal-body{display:grid !important;grid-template-columns:1fr 1fr;gap:12px !important;align-content:start;padding:14px 20px 16px !important}
 ${S} #lgb-core-custom-sections{display:contents !important}
 ${S} .lgb-modal-sec{padding:12px 14px 14px !important;gap:10px !important}
 ${S} #lgb-modal-league-chips,${S} .lgb-modal-sec:has(#lgb-modal-league-chips){grid-column:1 / -1}
 ${S} .lgb-modal-sec:has(#lgb-modal-league-chips){grid-column:1 / -1}
 ${S} .lgb-modal-forecast{align-self:stretch}
 ${S} .lgb-modal-options{grid-template-columns:1fr 1fr !important}
 ${S} .lgb-modal-opt-card{padding:10px 11px !important;gap:5px}
 ${S} .lgb-modal-opt-desc{font-size:10.5px !important;line-height:1.35 !important}
 ${S} .lgb-modal-opt-head{font-size:12px !important}
}
/* short screens: tighten vertical rhythm */
@media (max-height:780px){
 ${S} .lgb-modal-head{padding:11px 18px !important}
 ${S} #lgb-modal-icon{width:36px;height:36px;font-size:18px !important}
 ${S} .lgb-modal-body{gap:9px !important;padding-top:10px !important;padding-bottom:12px !important}
 ${S} .lgb-modal-sec{padding:10px 12px 11px !important;gap:8px !important}
 ${S} .lgb-modal-preset-btn{padding:8px 0 !important}
 ${S} .lgb-modal-input-wrap{height:42px !important}
 ${S} .lgb-modal-input-wrap input{font-size:18px !important}
 ${S} [id^="lgb-legs-btn-"]{padding:8px 4px !important}
 ${S} [id^="lgb-core-steps-btn-"]{padding:8px 0 !important}
 ${S} .lgb-modal-chip{padding:6px 11px !important;font-size:11.5px !important}
 ${S} .lgb-modal-forecast{padding:10px 14px !important}
 ${S} .lgb-modal-forecast .fv{font-size:22px !important}
 ${S} .lgb-modal-foot{padding:10px 18px 12px !important}
 ${S} .lgb-modal-foot button{height:42px}
}
/* very short screens (e.g. 1024x600): drop secondary text so every setting still fits */
@media (max-height:680px) and (min-width:760px){
 ${S} #lgb-modal-subheading{display:none}
 ${S} .lgb-modal-head{padding:8px 18px !important}
 ${S} .lgb-modal-body{gap:7px !important;padding-top:8px !important;padding-bottom:9px !important}
 ${S} .lgb-modal-sec{padding:8px 12px 9px !important;gap:6px !important}
 ${S} [id^="lgb-legs-btn-"] span{display:none}
 ${S} [id^="lgb-legs-btn-"]{padding:10px 4px !important}
 ${S} .lgb-modal-chips{gap:6px !important}
 ${S} .lgb-modal-chip{padding:5px 10px !important;font-size:11px !important}
 ${S} .lgb-modal-opt-desc{display:none}
 ${S} .lgb-modal-opt-card{padding:8px 10px !important}
 ${S} .lgb-modal-forecast{padding:8px 14px !important}
 ${S} .lgb-modal-forecast .fv{font-size:20px !important}
 ${S} .lgb-modal-foot{padding:8px 18px 10px !important}
 ${S} .lgb-modal-foot button{height:38px}
}
/* phones / narrow windows: single column, compact everything so all settings fit one screen */
@media (max-width:759px){
 ${S}{width:calc(100vw - 12px) !important;border-radius:18px !important;max-height:calc(100dvh - 12px) !important}
 ${S} .lgb-modal-head{padding:8px 12px !important}
 ${S} #lgb-modal-icon{width:30px !important;height:30px !important;font-size:15px !important;border-radius:10px !important}
 ${S} #lgb-modal-heading{font-size:12px !important;letter-spacing:.03em !important;white-space:nowrap}
 ${S} #lgb-modal-subheading,${S} #lgb-modal-steps-badge{display:none !important}
 ${S} .lgb-modal-close{width:30px !important;height:30px !important}
 ${S} .lgb-modal-body{padding:8px 10px 10px !important;gap:7px !important}
 ${S} #lgb-core-custom-sections{gap:7px !important}
 ${S} .lgb-modal-sec{padding:8px 10px 9px !important;gap:6px !important;border-radius:14px !important}
 ${S} .lgb-modal-label{flex-wrap:nowrap !important;gap:6px !important;font-size:9px !important;letter-spacing:.07em !important;white-space:nowrap;align-items:center}
 ${S} .lgb-modal-label > span:last-child:not(:first-child):not(.lgb-chip){font-size:9px !important;white-space:nowrap}
 ${S} .lgb-chip{font-size:8.5px !important;padding:2px 7px !important;white-space:nowrap}
 ${S} .lgb-modal-presets{grid-template-columns:repeat(6,1fr) !important;gap:5px !important}
 ${S} .lgb-modal-preset-btn{font-size:11px !important;padding:6px 0 !important;border-radius:10px !important}
 ${S} .lgb-modal-input-wrap{height:36px !important;padding:0 12px !important;border-radius:11px !important}
 ${S} .lgb-modal-input-wrap input{font-size:17px !important}
 ${S} .lgb-modal-input-wrap > span{font-size:16px !important}
 ${S} .grid:has(> #lgb-legs-btn-1){gap:5px !important}
 ${S} [id^="lgb-legs-btn-"]{padding:6px 2px !important;font-size:12px !important;border-radius:10px !important}
 ${S} [id^="lgb-legs-btn-"] span{display:none !important}
 ${S} .grid:has(> #lgb-core-steps-btn-5){gap:5px !important}
 ${S} [id^="lgb-core-steps-btn-"]{padding:6px 0 !important;font-size:12px !important;border-radius:10px !important}
 ${S} #lgb-core-steps-input{width:48px !important;padding:6px 4px !important;font-size:12px !important}
 ${S} #lgb-modal-odds-slider{height:6px !important}
 ${S} .flex:has(> #lgb-modal-odds-slider) > div{min-width:84px !important;padding:5px 8px !important}
 ${S} #lgb-modal-odds-input{font-size:13px !important}
 ${S} .flex.justify-between.font-mono{font-size:8.5px !important;white-space:nowrap;gap:2px;margin-top:0 !important}
 ${S} .lgb-modal-chips{gap:5px !important}
 ${S} .lgb-modal-chip{padding:5px 9px !important;font-size:10.5px !important;gap:5px !important}
 ${S} .lgb-modal-chip::before{width:6px;height:6px}
 ${S} .lgb-modal-forecast{padding:8px 12px !important;border-radius:14px !important}
 ${S} .lgb-modal-forecast .fv{font-size:19px !important}
 ${S} .lgb-modal-forecast .ft{font-size:9px !important}
 ${S} .lgb-modal-forecast .froi{font-size:11px !important}
 ${S} .lgb-modal-options{grid-template-columns:1fr 1fr !important;gap:6px !important}
 ${S} .lgb-modal-opt-card{padding:7px 9px !important;gap:3px !important;border-radius:12px !important}
 ${S} .lgb-modal-opt-head{font-size:11px !important}
 ${S} .lgb-modal-opt-desc{display:none !important}
 ${S} .lgb-modal-foot{padding:8px 10px calc(8px + env(safe-area-inset-bottom,0px)) !important;gap:8px !important}
 ${S} .lgb-modal-foot button{height:40px !important;font-size:12.5px !important;padding:0 10px !important}
 ${S} .lgb-modal-foot .lgb-modal-btn-cancel{flex:0 0 28% !important}
 ${S} .lgb-modal-sec:has(#lgb-legs-btn-1) .lgb-chip,${S} .lgb-modal-sec:has(#lgb-core-steps-btn-5) .lgb-chip{display:none !important}
 ${S} .lgb-modal-chips + .lgb-modal-chips,${S} .lgb-modal-sec:has(#lgb-modal-league-chips) *{margin-top:0 !important}
 ${S} .lgb-modal-sec:has(#lgb-modal-league-chips){gap:5px !important}
 ${S} .lgb-modal-sec:has(#lgb-modal-league-chips) > div{gap:5px !important;row-gap:5px !important}
 ${S} .lgb-modal-chip{padding:4px 8px !important}
 ${S} .lgb-modal-input-wrap{height:32px !important}
}`;
    const st = document.createElement('style');
    st.id = 'lgb-core-modal-redesign';
    st.textContent = css;
    document.head.appendChild(st);

    // The HTML source carries broken "•" / "?" bullet glyphs; the new chips draw their own dot.
    const cleanLabels = () => {
      document.querySelectorAll('#ladder-modal-sheet .lgb-modal-chip').forEach(c => {
        if (c.children.length === 0) c.textContent = c.textContent.replace(/^[\s•?·]+/, '').trim();
      });
      document.querySelectorAll('#ladder-modal-sheet .lgb-modal-opt-head > span:first-child').forEach(s => {
        if (/^\s*[•?]\s*/.test(s.textContent)) s.textContent = '↻ ' + s.textContent.replace(/^\s*[•?]\s*/, '');
      });
    };
    const syncSliderFill = () => {
      const sl = document.getElementById('lgb-modal-odds-slider');
      if (!sl) return;
      const mn = parseFloat(sl.min) || 0, mx = parseFloat(sl.max) || 100, v = parseFloat(sl.value) || mn;
      sl.style.setProperty('--fill', (((v - mn) / (mx - mn)) * 100).toFixed(1) + '%');
    };
    const refresh = () => { cleanLabels(); syncSliderFill(); };
    // The modal markup may not exist yet when this file loads, so hook the opener + delegate events on document.
    const _origOpen = window.openLadderCustomizerModal;
    if (typeof _origOpen === 'function') {
      window.openLadderCustomizerModal = function () {
        const r = _origOpen.apply(this, arguments);
        setTimeout(refresh, 0);
        setTimeout(refresh, 120);
        return r;
      };
    }
    document.addEventListener('input', (e) => { if (e.target && e.target.closest && e.target.closest('#ladder-customizer-modal')) setTimeout(syncSliderFill, 0); });
    document.addEventListener('click', (e) => { if (e.target && e.target.closest && e.target.closest('#ladder-customizer-modal')) setTimeout(refresh, 0); });
    refresh();
  })();

  })();
