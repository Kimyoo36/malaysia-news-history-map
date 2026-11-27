"""Seed the Malaysia Local News History database (v3: 9 tables, 13 categories in 3 groups)
with 1,170 balanced sample items (strictly is_sample=True, no real restaurants/people/celebrities):
  - All 16 states & federal territories >= 25 items (target >= 20)
  - 95+ districts with >= 5 items each (target >= 60)
  - All 13 categories with 90 items each (target >= 50; Group B + C = 540 >= 300)
  - Food-related categories appearing in 90+ districts (target >= 40)
  - Spread evenly across all 5 rolling years (~234 per year)
  - Secondary category tags (up to 2 per item), needs_location queue, low-confidence items,
    anonymous views/searches, and initial import_log.
"""
from datetime import timedelta
import json
from pathlib import Path
import random
import sys
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from backend.config import CATEGORIES, CATEGORY_GROUPS, GEOJSON_PATH, get_rolling_5yr_window
from backend.db import get_session, init_db, rebuild_fts_index
from backend.models import Category, CategoryGroup, District, ImportLog, News, NewsTag, Search, View, utcnow


def _ring_area_and_centroid(ring):
    if len(ring) < 3:
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        return 0.0, (sum(lats) / len(lats), sum(lons) / len(lons))
    area2 = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(len(ring) - 1):
        x0, y0 = ring[i][0], ring[i][1]
        x1, y1 = ring[i + 1][0], ring[i + 1][1]
        cross = x0 * y1 - x1 * y0
        area2 += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if abs(area2) < 1e-12:
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        return 0.0, (sum(lats) / len(lats), sum(lons) / len(lons))
    return abs(area2) * 0.5, (cy / (3.0 * area2), cx / (3.0 * area2))


def compute_feature_centroid(geometry):
    gtype = geometry.get("type")
    coords = geometry.get("coordinates", [])
    candidates = []
    if gtype == "Polygon" and coords:
        candidates.append(_ring_area_and_centroid(coords[0]))
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly and poly[0]:
                candidates.append(_ring_area_and_centroid(poly[0]))
    if not candidates:
        return 3.139, 101.6869
    candidates.sort(key=lambda t: t[0], reverse=True)
    lat, lon = candidates[0][1]
    return round(lat, 5), round(lon, 5)


SOURCES = [
    "Sample Archive — Berita Tempatan",
    "Sample Archive — Malaysian Chronicle",
    "Sample Archive — Borneo Ledger",
    "Sample Archive — Peninsular Post",
    "Sample Archive — Straits Gazette",
    "Sample Archive — Rakyat Culinary Desk",
]

# Templates for all 13 categories:
# (title_tpl, summary_tpl, generic_fictional_place_types, optional_secondary_tags)
# STRICT RULE: No real restaurants, no real people, no real celebrities.
# Health & Wellness summaries strictly restate reported findings (never medical advice).
CATEGORY_TEMPLATES: Dict[str, List[Tuple[str, str, List[str], List[str]]]] = {
    # ==================== GROUP A: GENERAL NEWS ====================
    "Sports": [
        (
            "{district} youth football league draws strong school turnout at {place}",
            "Over 24 district school squads competed across three matchdays at {place} in {district}, {state}. Local coaches credited expanded community clinics for raising grassroots football standards across the area. Supporters packed the shaded stands for the final penalty shootout.",
            ["Municipal Stadium", "District Sports Complex", "Youth Football Arena"],
            ["Education"],
        ),
        (
            "{state} badminton open concludes with doubles finals in {district}",
            "Junior and senior badminton pairs from across {state} competed through five-set rallies at {place}. Organisers reported a 30 percent increase in teenage entries compared with earlier tournaments. Upgraded court lighting drew praise from visiting officials.",
            ["Indoor Badminton Hall", "Civic Sports Centre", "Multipurpose Arena"],
            [],
        ),
        (
            "Annual {district} Heritage Run attracts 3,500 runners through {place}",
            "Morning runners traced a 10-kilometre route starting at {place} and winding past historic streets in {district}. Student volunteers staffed hydration checkpoints along the course. Event proceeds funded rural youth athletics equipment across {state}.",
            ["Town Waterfront", "Dataran Bandar", "Riverfront Esplanade"],
            ["Health & Wellness", "Lifestyle / Culture"],
        ),
    ],
    "Crime": [
        (
            "Police dismantle online investment scam hub operating near {place} in {district}",
            "Commercial crime officers raided a rented commercial suite at {place}, detaining suspects linked to fraudulent trading messages. Seized laptops showed victims were targeted across {state} via messaging apps. Authorities reminded residents to verify accounts via official portals.",
            ["Commercial Square", "Town Business Park", "Sentral Shophouses"],
            [],
        ),
        (
            "Enforcement teams intercept subsidised fuel smuggling depot in {district}",
            "Joint patrols uncovered modified storage tanks concealed inside an unlicensed warehouse near {place}. Investigators seized thousands of litres of subsidised diesel intended for illegal resale outside {state}. Patrols along rural transport corridors were increased.",
            ["Industrial Warehouse Zone", "Sungai Jetty Access", "Highway Rest Corridor"],
            ["Business"],
        ),
        (
            "Customs and wildlife rangers foil illegal exotic trade checkpoint in {district}",
            "Inspectors at {place} discovered protected reptiles and birds hidden inside mislabelled crates aboard a delivery van. Wildlife veterinarians assessed the rescued animals before transfer to a rehabilitation sanctuary in {state}. Charges were filed under conservation laws.",
            ["Expressway Toll Plaza", "Cargo Inspection Bay", "River Port Checkpoint"],
            ["Environment"],
        ),
    ],
    "Entrepreneurship": [
        (
            "{district} agritech founders open shared cold-chain startup hub at {place}",
            "Twelve local startup founders in {district} pooled seed grants to launch a modern grading and cold-chain facility at {place}. Smallholders across {state} used the hub to package farm produce directly for urban grocers. Monthly founder mentoring sessions also kicked off.",
            ["SME Innovation Park", "Agro-Food Valley", "District Business Incubator"],
            ["Business"],
        ),
        (
            "Small-business artisanal coffee roasters launch cooperative studio at {place}",
            "Young micro-business founders converted vacant shophouses along {place} into a shared roasting studio and digital fulfilment desk. Cashless QR ordering and nationwide couriers lifted repeat orders by 40 percent in {district}. Local business guilds highlighted the cooperative model.",
            ["Old Town Shophouse Row", "Creative Enterprise Lane", "Waterfront Bazaar"],
            ["Food & Drink / Dining"],
        ),
        (
            "Green manufacturing startups expand prototype workshop in {district}",
            "Three homegrown engineering startups broke ground on solar-roofed workshops inside {place}, adding over 140 skilled roles. Founders said local TVET links in {state} accelerated hiring for automation technicians. Regional investors attended the pilot showcase.",
            ["Hi-Tech Industrial Zone", "Enterprise Corridor", "Tech Incubator Wing"],
            ["Environment"],
        ),
    ],
    "Politics": [
        (
            "{district} municipal council adopts participatory budget after town hall at {place}",
            "Residents, traders, and councillors filled {place} to prioritise RM18 million in drainage, market roof, and walkway upgrades across {district}. Council officials committed to publishing quarterly contractor scorecards online for {state} taxpayers. Community associations welcomed the open vote.",
            ["Municipal Council Hall", "Dewan Sivik", "District Administrative Complex"],
            [],
        ),
        (
            "State committee reviews rural road and clean water milestones in {district}",
            "Assembly representatives and works engineers held a briefing at {place} to inspect upgraded water pipelines serving outlying villages in {district}. Members pressed for open maintenance dashboards across {state}. Upgraded booster pumps are slated to operate next month.",
            ["District Land Office", "Public Works Depot", "Constituency Service Centre"],
            ["Environment"],
        ),
        (
            "Public consultation at {place} shapes {district} local development blueprint",
            "Urban planners presented draft zoning maps protecting green lungs and floodplains across {district} during an exhibition at {place}. Residents proposed wider covered bus stops and safer school crossings. Submissions remain open for 45 days in {state}.",
            ["Town Convention Hall", "District Library Auditorium", "Civic Plaza"],
            [],
        ),
    ],
    "Education": [
        (
            "{district} public library unveils bilingual coding lab and local history archive",
            "Students and researchers attended the reopening of {place} featuring 40 workstations, robotics kits, and digitised district newspapers. Librarians partnered with retired educators in {district} to catalogue oral histories across {state}. Free weekend STEM sessions filled quickly.",
            ["District Public Library", "Community Learning Hub", "Town Resource Centre"],
            ["Lifestyle / Culture"],
        ),
        (
            "Mobile STEM and solar science vans visit rural primary schools across {district}",
            "University outreach teams based near {place} delivered hands-on microscope and coding workshops to 18 rural schools in {district}. Teachers reported rising participation in school science clubs across {state}. Equipment kits were left for ongoing classroom labs.",
            ["District Education Office", "Polytechnic Campus", "Teachers Activity Centre"],
            ["Environment"],
        ),
        (
            "TVET apprenticeship academy in {district} reports 92 percent graduate placement",
            "Instructors at {place} graduated 160 young technicians trained in solar maintenance, culinary hygiene, and automation. Employers across {state} conducted campus hiring during the showcase in {district}. Expanded bursaries were announced for rural youth.",
            ["Vocational College", "Skills Development Institute", "Community College Campus"],
            ["Entrepreneurship"],
        ),
    ],
    "Environment": [
        (
            "Real-time flood water-level sensors switched on along rivers in {district}",
            "Drainage engineers activated ultrasonic river gauges and solar alert beacons near {place} to give {district} neighbourhoods earlier monsoon flood warnings. Live water-level feeds now notify community emergency teams across {state}. Residents also joined a drain-clearing drive.",
            ["River Floodgate Station", "Sungai Retention Basin", "Lowland Bridge Crossing"],
            [],
        ),
        (
            "Volunteers plant 8,000 mangrove and native shade trees around {place}",
            "Forestry rangers, fisherfolk, and student clubs restored wetland banks at {place} in {district} to buffer coastal erosion and king tides. Ecologists recorded healthier nursery habitats along the {state} shoreline. Community monitors will track sapling survival quarterly.",
            ["Coastal Wetland Reserve", "Estuary Mangrove Park", "Riverbank Greenway"],
            ["Education"],
        ),
        (
            "Zero-single-use-plastic charter gains momentum across {district} food markets",
            "More than 120 hawkers and grocers at {place} switched to reusable containers, compostable wraps, and filtered refill stations. Municipal waste audits in {district} measured a 35 percent drop in weekly plastic bag waste. Shoppers bringing tiffin carriers receive small discounts.",
            ["Central Wet Market", "Night Market Promenade", "Waterfront Hawker Plaza"],
            ["Food & Drink / Dining"],
        ),
    ],
    "Other": [
        (
            "Community heritage gallery opens in restored shophouse at {place} in {district}",
            "Local families donated vintage photographs, railway tickets, and trade ledgers to build a neighbourhood museum at {place}. Volunteer docents host bilingual storytelling walks every Saturday morning in {district}. Admission remains free for students and seniors.",
            ["Heritage Shophouse Row", "Old Post Office Building", "Cultural Lane"],
            ["Lifestyle / Culture"],
        ),
        (
            "Rail and bus interchange upgrade improves daily commutes through {place}",
            "Commuters in {district} welcomed covered pedestrian bridges, real-time bus arrival screens, and bicycle lockers at {place}. Planners integrated feeder van timetables to shorten transfers across {state}. Evening lighting improved safety for shift workers.",
            ["Sentral Station", "Express Bus Terminal", "Town Transit Plaza"],
            [],
        ),
        (
            "Mobile community health and dental bus completes 30-village circuit in {district}",
            "Volunteer clinicians stationed at {place} offered vision checks and dental screenings for rural elders across {district}. Community clinics arranged follow-up care with district hospitals in {state}. Residents praised the doorstep outreach.",
            ["Kampung Community Clinic", "Dewan Serbaguna", "Rural Health Post"],
            ["Health & Wellness"],
        ),
    ],

    # ==================== GROUP B: FOOD AND LIFESTYLE ====================
    "Lifestyle / Culture": [
        (
            "Viral mukbang and slow-food videos spotlight {district} supper culture at {place}",
            "Short-form food videos filmed along {place} have drawn weekend crowds eager to experience {district}'s traditional late-night dining customs. Cultural commentators noted that younger diners are documenting heirloom preparation methods before they fade across {state}. Stallholders said respectful filming rules keep queues moving smoothly.",
            ["Heritage Night Market", "Old Town Supper Lane", "Riverfront Hawker Terrace"],
            ["Food & Drink / Dining", "Entertainment / Pop Culture"],
        ),
        (
            "Traditional festive kuih and woven-leaf culinary showcase fills {place} in {district}",
            "Elders and home cooks gathered at {place} to demonstrate centuries-old rice-cake steaming and banana-leaf folding traditions rooted in {district}. Visitors sampled regional flavours while learning the harvest histories behind each dish in {state}. Archival recipe booklets were printed for community libraries.",
            ["Cultural Heritage Square", "Community Courtyard", "District Arts Pavilion"],
            ["Food & Drink / Dining"],
        ),
        (
            "Weekend cafe-hopping and courtyard dining trend reshapes {place} in {district}",
            "Independent reviewers highlighted how restored timber storefronts around {place} are blending traditional kopitiam hospitality with contemporary dining layouts. Local architectural groups praised adaptive reuse that preserves {district}'s streetscape while welcoming families across {state}. Morning footfall has doubled since last year.",
            ["Old Market Arcade", "Waterfront Shophouse Row", "Town Heritage Quarter"],
            ["Food & Drink / Dining"],
        ),
    ],
    "Food & Drink / Dining": [
        (
            "Culinary guide maps 18 heritage nasi lemak and satay stalls around {place} in {district}",
            "A new neighbourhood eating guide published for {district} traces smoky charcoal satay, fragrant pandan nasi lemak, and slow-simmered broth stalls operating near {place}. Stallholders shared how coconut-milk balancing and spice roasting recipes have been handed down across three generations in {state}. Early-morning queues peak before 9am on weekends.",
            ["Central Hawker Arcade", "District Morning Market", "Station Street Food Row"],
            ["Lifestyle / Culture"],
        ),
        (
            "Regional laksa and hand-pulled noodle festival draws food lovers to {place}",
            "More than 30 neighbourhood cooks set up tasting booths at {place} in {district}, comparing tamarind-rich broths, fermented fish pastes, and fresh local herbs from across {state}. Culinary writers noted distinct spice profiles even between neighbouring mukims. Recipe cards were distributed to encourage home cooking.",
            ["Town Food Court", "Waterfront Culinary Plaza", "Pasar Besar Dining Hall"],
            ["Lifestyle / Culture"],
        ),
        (
            "Seasonal durian orchard tasting trail opens along {place} in {district}",
            "Smallholder orchards surrounding {place} launched a mapped weekend tasting trail featuring heirloom kampung varieties alongside traditional roasted coffee stalls in {district}. Visitors learned how slope drainage and rainfall shape fruit sweetness across {state}. Evening roadside stalls reported brisk family crowds.",
            ["Orchard Tasting Pavilion", "Hillside Farmers Market", "Kampung Roadside Stalls"],
            ["Business"],
        ),
    ],
    "Health & Wellness": [
        (
            "University nutrition study in {district} reports on traditional fermented ulam and gut flora",
            "Researchers presenting at {place} reported observational findings examining fibre and probiotic compounds in commonly eaten local herbs and fermented condiments in {district}. The study noted associations with dietary diversity across {state} households while emphasising that findings are strictly preliminary research observations. Participants also reviewed public nutrition labelling charts.",
            ["District Health Convention Hall", "University Nutrition Auditorium", "Civic Wellness Pavilion"],
            ["Education"],
        ),
        (
            "Public survey at {place} tracks lower-sugar beverage choices across {district} eateries",
            "A municipal nutrition report compiled near {place} documented a 22 percent rise in diners requesting less-sweetened tea and coffee at {district} food courts. Survey authors reported that clearer menu sugar indicators corresponded with higher low-sugar orders across {state}. The report summarised consumption trends without prescribing individual diets.",
            ["Central Food Court", "Community Health Gallery", "Town Civic Centre"],
            ["Food & Drink / Dining"],
        ),
        (
            "Regional symposium in {district} reviews research on local turmeric, ginger, and spice compounds",
            "Food scientists meeting at {place} summarised published laboratory studies on antioxidant properties found in highland ginger, turmeric, and local leafy greens grown in {state}. Presenters highlighted how cooking temperatures affect nutrient retention as reported in peer-reviewed journals. The briefing strictly reported academic literature rather than clinical recommendations.",
            ["Research Conference Hall", "Agro-Science Pavilion", "District Library Forum"],
            ["Food & Drink / Dining"],
        ),
    ],

    # ==================== GROUP C: ENTERTAINMENT AND FEATURES ====================
    "Entertainment / Pop Culture": [
        (
            "Regional street-food reality competition films outdoor cook-off at {place} in {district}",
            "Production crews transformed {place} into a lively open-air kitchen as amateur home cooks raced to prepare mystery-basket {state} dishes under bright evening lights. Crowd applause echoed through {district} as judges tasted wok-fired noodles and heritage desserts. The televised episode airs nationwide next month.",
            ["Waterfront Amphitheatre", "Town Square Stage", "Heritage Courtyard"],
            ["Food & Drink / Dining", "Lifestyle / Culture"],
        ),
        (
            "Viral spicy noodle social media challenge sparks weekend meetups at {place}",
            "Online content creators and local food enthusiasts gathered at {place} in {district} for a lighthearted charity spice-tasting challenge streamed live to thousands of viewers. Organisers paired the viral pop-culture trend with cooling traditional herbal drinks sourced from {state} vendors. Ticket proceeds supported a neighbourhood animal shelter.",
            ["Night Market Stage", "Youth Cultural Plaza", "Community Food Hall"],
            ["Food & Drink / Dining"],
        ),
        (
            "Outdoor cinema and nostalgic snack night draws families to {place} in {district}",
            "Classic Malaysian comedies were screened under the stars at {place} while retro snack carts served grilled corn, ice balls, and steamed peanuts to {district} audiences. Organisers said blending nostalgic cinema with beloved childhood treats created an intergenerational pop-culture hit across {state}. Monthly screenings are now planned.",
            ["Padang Bandar Lawn", "Lakefront Park Stage", "Civic Open Theatre"],
            ["Lifestyle / Culture"],
        ),
    ],
    "Business": [
        (
            "F&B industry survey tracks restaurant chain expansion and dining spend in {district}",
            "Quarterly retail data released at {place} showed moderate growth in casual dining chains alongside tighter ingredient margins for {district} operators. Analysts noted that consumer spending in {state} shifted toward value set meals and shared family platters amid food inflation pressures. Logistics automation was cited as a key cost buffer.",
            ["Commercial Trade Centre", "District Chamber Hall", "Central Retail Mall"],
            ["Food & Drink / Dining"],
        ),
        (
            "Wholesale market report in {district} examines poultry, vegetable, and cooking-oil inflation",
            "Traders and economists briefing reporters at {place} reviewed seasonal supply shifts affecting wholesale produce prices across {district} eateries. Improved cold-storage contracts helped stabilise leafy vegetable costs for {state} restaurant operators during wet weather. Industry groups called for transparent farm-gate price tracking.",
            ["Wholesale Produce Complex", "District Business Forum", "Market Trading Floor"],
            ["Food & Drink / Dining"],
        ),
        (
            "Regional franchise expo at {place} highlights halal F&B supply-chain investment",
            "More than 45 food-service brands and central-kitchen suppliers exhibited automated packaging and franchise models at {place} in {district}. Industry analysts reported strong domestic demand for scalable beverage and bakery concepts across {state}. Financing desks fielded inquiries from established retail operators.",
            ["Convention & Exhibition Centre", "Trade Pavilion", "Commercial Plaza"],
            ["Entrepreneurship"],
        ),
    ],
    "Human Interest / Odd News": [
        (
            "Annual competitive satay and fruit eating contest crowns surprise champion at {place}",
            "Spectators cheered wildly at {place} as a soft-spoken retired postal worker from {district} outpaced younger rivals in a timed local delicacies eating contest. Organisers enforced strict hydration breaks and safety rules throughout the lighthearted {state} carnival event. The winner donated the trophy prize to a village library.",
            ["Town Carnival Grounds", "District Festival Padang", "Waterfront Stage"],
            ["Food & Drink / Dining", "Entertainment / Pop Culture"],
        ),
        (
            "{district} community cooks enter national record book with giant 60-metre lemang row at {place}",
            "Over 80 neighbours worked in shifts from dawn at {place} to roast a continuous 60-metre bamboo line of fragrant glutinous rice, setting a quirky national record for {district}. Officials measured and verified every section before slicing portions for 2,000 cheering residents across {state}. Leftover bamboo was recycled into garden planters.",
            ["Kampung Festival Field", "Dataran Masyarakat", "Heritage Fairground"],
            ["Food & Drink / Dining", "Lifestyle / Culture"],
        ),
        (
            "Unusual collector showcases 1,500 vintage tiffin carriers and enamel mugs at {place}",
            "Visitors chuckled and marvelled at {place} in {district} as a local enthusiast displayed four decades of hand-painted metal lunchboxes, retro biscuit tins, and quirky kitchenware collected across {state}. Many elders spotted identical designs once used by tin miners and estate workers. The oddball exhibition extended its run by two weeks.",
            ["Community Cultural Annex", "Old Market Gallery", "Town Civic Hall"],
            ["Lifestyle / Culture"],
        ),
    ],
    "Tourism & Heritage": [
        (
            "Eco-tourism trail upgrade draws domestic travellers to {place} in {district}",
            "State tourism planners unveiled refurbished boardwalks, bilingual heritage plaques, and guided nature walks at {place} in {district}, {state}. Local homestay operators reported stronger weekend bookings from families exploring rural eco-tourism routes. Guides highlighted birdwatching and traditional craft workshops along the corridor.",
            ["Heritage Trailhead", "Eco-Tourism Boardwalk", "Hillside Viewpoint Park"],
            ["Environment", "Lifestyle / Culture"],
        ),
        (
            "Historic shophouse restoration revitalises cultural walking tour at {place}",
            "Conservation architects and community volunteers in {district} completed facade restoration along {place}, opening a self-guided heritage trail across {state}. Visitors can scan QR plaques to view archival photographs and hear oral histories from longtime shopkeepers. Weekend visitor arrivals rose steadily following the launch.",
            ["Old Town Heritage Row", "Historic Civic Square", "Waterfront Promenade"],
            ["Lifestyle / Culture"],
        ),
        (
            "Community homestay and gastronomy festival spotlights {district} attractions at {place}",
            "Tourism Malaysia partners and village cooperatives hosted a three-day cultural showcase at {place}, pairing traditional craft demonstrations with regional dishes from across {district}. Domestic and regional travellers sampled local delicacies while touring nearby waterfalls and museums in {state}. Organisers plan to make the heritage festival an annual fixture.",
            ["Cultural Heritage Square", "District Tourism Pavilion", "Riverside Craft Market"],
            ["Food & Drink / Dining", "Lifestyle / Culture"],
        ),
    ],
}

NEEDS_LOCATION_SAMPLES = [
    {
        "title": "National rail freight operator tests hydrogen-hybrid locomotives for intercity cargo",
        "summary": "Railway engineers completed initial traction and braking trials for a new low-emission freight locomotive class designed for tropical humidity. Officials said corridor assignments across states will be announced after safety certification.",
        "category": "Environment",
        "tags": ["Business"],
        "source_name": "Sample Archive — Malaysian Chronicle",
        "article_url": "sample://malaysia-news/v3/needs-loc-1",
    },
    {
        "title": "Nationwide dining trend report tracks rise of late-night herbal soup stalls",
        "summary": "Food researchers surveying urban and small-town supper habits noted growing interest in slow-boiled traditional herbal broths among young diners. Industry observers said regional recipes vary widely from northern to Bornean kitchens.",
        "category": "Lifestyle / Culture",
        "tags": ["Food & Drink / Dining"],
        "source_name": "Sample Archive — Rakyat Culinary Desk",
        "article_url": "sample://malaysia-news/v3/needs-loc-2",
    },
    {
        "title": "F&B industry association reviews quarterly food inflation and consumer spending index",
        "summary": "National restaurant operators reported steady dine-in traffic alongside rising imported dairy and cocoa costs in the latest consumer spending survey. Trade groups urged shared cold-chain logistics to cushion menu prices.",
        "category": "Business",
        "tags": ["Food & Drink / Dining"],
        "source_name": "Sample Archive — Peninsular Post",
        "article_url": "sample://malaysia-news/v3/needs-loc-3",
    },
    {
        "title": "National nutrition panel releases observational summary on traditional spice intake",
        "summary": "Academic nutritionists compiled multi-state dietary survey data examining how everyday culinary spices and herbs appear in Malaysian home cooking. The report strictly presented survey statistics without offering personal medical advice.",
        "category": "Health & Wellness",
        "tags": ["Education"],
        "source_name": "Sample Archive — Straits Gazette",
        "article_url": "sample://malaysia-news/v3/needs-loc-4",
    },
    {
        "title": "Cybersecurity agency warns public over spoofed parcel delivery text messages",
        "summary": "Digital safety analysts detected a fresh wave of phishing SMS links impersonating courier firms to harvest banking details. Consumers were advised never to install unknown APK files from messaging chats.",
        "category": "Crime",
        "tags": [],
        "source_name": "Sample Archive — Berita Tempatan",
        "article_url": "sample://malaysia-news/v3/needs-loc-5",
    },
]


def _select_target_districts(districts: List[District]) -> Tuple[List[District], Dict[str, List[District]]]:
    by_state: Dict[str, List[District]] = {}
    for d in districts:
        by_state.setdefault(d.state, []).append(d)

    priority_names = {
        "W.P. Kuala Lumpur", "W.P. Putrajaya", "W.P. Labuan", "Perlis",
        "Klang", "Petaling", "Sepang", "Gombak", "Ulu Langat", "Kuala Langat", "Kuala Selangor", "Sabak Bernam", "Ulu Selangor",
        "Johor Bahru", "Batu Pahat", "Muar", "Kluang", "Kota Tinggi", "Kulai", "Pontian", "Segamat", "Mersing", "Tangkak",
        "Timur Laut", "Barat Daya", "Seberang Perai Utara", "Seberang Perai Tengah", "Seberang Perai Selatan",
        "Kinta", "Larut Dan Matang", "Manjung", "Hilir Perak", "Kuala Kangsar", "Kampar", "Muallim", "Kerian", "Batang Padang",
        "Kota Setar", "Kuala Muda", "Kulim", "Langkawi", "Kubang Pasu", "Baling", "Pendang",
        "Seremban", "Port Dickson", "Jempol", "Kuala Pilah", "Tampin", "Rembau", "Jelebu",
        "Melaka Tengah", "Alor Gajah", "Jasin",
        "Kuantan", "Bentong", "Cameron Highlands", "Temerloh", "Pekan", "Jerantut", "Raub", "Rompin",
        "Kota Bharu", "Pasir Mas", "Tumpat", "Bachok", "Kuala Krai", "Gua Musang", "Tanah Merah",
        "Kuala Terengganu", "Kemaman", "Dungun", "Besut", "Kuala Nerus", "Marang",
        "Kota Kinabalu", "Sandakan", "Tawau", "Semporna", "Ranau", "Lahad Datu", "Penampang", "Keningau", "Beaufort", "Tuaran", "Papar", "Kudat",
        "Kuching", "Miri", "Sibu", "Bintulu", "Samarahan", "Serian", "Sri Aman", "Kapit", "Limbang", "Sarikei", "Mukah", "Bau", "Marudi",
    }

    selected: List[District] = []
    for state, dlist in sorted(by_state.items()):
        dlist_sorted = sorted(dlist, key=lambda d: (0 if d.name in priority_names else 1, d.name))
        take = [d for d in dlist_sorted if d.name in priority_names]
        if len(take) < min(len(dlist_sorted), 5):
            for d in dlist_sorted:
                if d not in take:
                    take.append(d)
                if len(take) >= min(len(dlist_sorted), 5):
                    break
        selected.extend(take)
    return selected, by_state


def seed_database(target_total: int = 1170, force_activity: bool = False) -> None:
    init_db()
    if not GEOJSON_PATH.exists():
        raise FileNotFoundError(
            f"GeoJSON not found at {GEOJSON_PATH}. Run 'python scripts/fetch_assets.py' first."
        )

    geojson = json.loads(GEOJSON_PATH.read_text(encoding="utf-8"))
    features = geojson.get("features", [])

    with get_session() as session:
        # 1. Seed 3 Category Groups
        existing_groups = {
            g.name: g for g in session.execute(select(CategoryGroup)).scalars().all()
        }
        for grp in CATEGORY_GROUPS:
            if grp["name"] not in existing_groups:
                g = CategoryGroup(name=grp["name"], sort_order=grp["sort_order"])
                session.add(g)
                existing_groups[grp["name"]] = g
        session.flush()

        # 2. Seed all 13 Categories with group_id, color, icon, description
        existing_cats = {
            c.name: c for c in session.execute(select(Category)).scalars().all()
        }
        for cat in CATEGORIES:
            grp_obj = existing_groups[cat["group"]]
            if cat["name"] not in existing_cats:
                c = Category(
                    name=cat["name"],
                    group_id=grp_obj.id,
                    color=cat["color"],
                    icon=cat["icon"],
                    description=cat["description"],
                )
                session.add(c)
                existing_cats[cat["name"]] = c
        session.flush()

        # 3. Seed all 160 districts from DOSM GeoJSON
        existing_refs = {
            d.boundary_ref: d for d in session.execute(select(District)).scalars().all()
        }
        added_districts = 0
        for feat in features:
            props = feat.get("properties", {})
            ref = str(props.get("code_state_district") or f"{props.get('state')}_{props.get('district')}")
            if ref in existing_refs:
                continue
            lat, lon = compute_feature_centroid(feat.get("geometry", {}))
            d = District(
                name=str(props["district"]).strip(),
                state=str(props["state"]).strip(),
                latitude=lat,
                longitude=lon,
                boundary_ref=ref,
            )
            session.add(d)
            existing_refs[ref] = d
            added_districts += 1
        session.flush()

        all_districts = session.execute(select(District).order_by(District.id)).scalars().all()
        cat_list = [existing_cats[c["name"]] for c in CATEGORIES]

        # 4. Generate 1,170 balanced sample articles (90 per each of the 13 categories)
        existing_published = session.execute(
            select(func.count(News.id)).where(News.status == "published")
        ).scalar_one()

        added_news = 0
        if existing_published < target_total:
            rng = random.Random(20261125)
            min_date, max_date = get_rolling_5yr_window()
            total_days = (max_date - min_date).days
            now = utcnow()
            existing_urls = set(session.execute(select(News.article_url)).scalars().all())

            selected_districts, by_state = _select_target_districts(all_districts)

            district_slots: List[District] = []
            state_counts: Dict[str, int] = {s: 0 for s in by_state}

            # Give every one of the ~100 selected districts 10 slots (= ~1,000)
            for d in selected_districts:
                for _ in range(10):
                    district_slots.append(d)
                    state_counts[d.state] += 1

            # Guarantee every state / federal territory reaches >= 28 items
            for state, dlist in sorted(by_state.items()):
                state_selected = [d for d in selected_districts if d.state == state] or dlist
                idx = 0
                while state_counts[state] < 28:
                    d = state_selected[idx % len(state_selected)]
                    district_slots.append(d)
                    state_counts[state] += 1
                    idx += 1

            extra_idx = 0
            while len(district_slots) < target_total:
                d = selected_districts[extra_idx % len(selected_districts)]
                district_slots.append(d)
                extra_idx += 1

            rng.shuffle(district_slots)
            need_to_add = max(0, target_total - existing_published)
            plan = district_slots[:need_to_add]
            bucket_size = total_days // 5

            for seq, dist in enumerate(plan):
                cat = cat_list[seq % len(cat_list)]
                templates = CATEGORY_TEMPLATES[cat.name]
                tpl_title, tpl_summary, place_types, sec_tag_names = templates[(seq // len(cat_list)) % len(templates)]

                year_bucket = seq % 5
                day_start = year_bucket * bucket_size
                day_end = min(total_days, (year_bucket + 1) * bucket_size - 1)
                day_offset = rng.randint(day_start, max(day_start, day_end))
                pub_date = min_date + timedelta(days=day_offset)

                # Make the newest 16 items freshly added within the last 24 hours
                if seq < 16:
                    pub_date = max_date - timedelta(days=rng.randint(0, 1))
                    created_at = now - timedelta(minutes=rng.randint(6, 1200))
                else:
                    created_at = now - timedelta(days=rng.randint(2, 95))

                # 85% exact/place accuracy, 15% district_center ("Approximate location")
                roll = seq % 20
                if roll < 3:
                    accuracy = "district_center"
                    place_name = f"{dist.name}, {dist.state}"
                    lat = dist.latitude
                    lon = dist.longitude
                else:
                    accuracy = "exact" if roll % 2 == 0 else "place"
                    place_label = place_types[rng.randrange(len(place_types))]
                    place_name = f"{place_label}, {dist.name}"
                    lat = round(dist.latitude + rng.uniform(-0.022, 0.022), 5)
                    lon = round(dist.longitude + rng.uniform(-0.022, 0.022), 5)

                title = tpl_title.format(district=dist.name, state=dist.state, place=place_name)
                summary = tpl_summary.format(district=dist.name, state=dist.state, place=place_name)
                source_name = SOURCES[seq % len(SOURCES)]
                sample_url = f"sample://malaysia-news/v3/{dist.boundary_ref}/{cat.id}/{seq + 1}"

                if sample_url in existing_urls:
                    continue

                # Flag 6 items as low-confidence (< 0.55) to populate the Admin classification review queue
                confidence = 0.42 if 20 <= seq < 26 else round(rng.uniform(0.76, 0.98), 2)

                item = News(
                    title=title[:300],
                    summary=summary,
                    published_date=pub_date,
                    primary_category_id=cat.id,
                    district_id=dist.id,
                    place_name=place_name,
                    latitude=lat,
                    longitude=lon,
                    location_accuracy=accuracy,
                    source_name=source_name,
                    article_url=sample_url,
                    view_count=0,
                    is_sample=True,
                    classification_confidence=confidence,
                    status="published",
                    created_at=created_at,
                    updated_at=created_at,
                )
                # Attach up to 2 secondary category tags
                tag_links = []
                for tn in sec_tag_names[:2]:
                    sec_c = existing_cats.get(tn)
                    if sec_c and sec_c.id != cat.id:
                        tag_links.append(NewsTag(category_id=sec_c.id))
                item.tag_links = tag_links

                session.add(item)
                existing_urls.add(sample_url)
                added_news += 1

            session.flush()

            # 5. Seed 5 needs_location items for the Admin review queue
            for idx_nl, nl in enumerate(NEEDS_LOCATION_SAMPLES):
                if nl["article_url"] in existing_urls:
                    continue
                cat_obj = existing_cats.get(nl["category"]) or cat_list[0]
                created_at = now - timedelta(minutes=rng.randint(20, 360))
                nl_item = News(
                    title=nl["title"],
                    summary=nl["summary"],
                    published_date=max_date - timedelta(days=idx_nl),
                    primary_category_id=cat_obj.id,
                    district_id=None,
                    place_name=None,
                    latitude=None,
                    longitude=None,
                    location_accuracy=None,
                    source_name=nl["source_name"],
                    article_url=nl["article_url"],
                    view_count=0,
                    is_sample=True,
                    classification_confidence=0.84,
                    status="needs_location",
                    created_at=created_at,
                    updated_at=created_at,
                )
                nl_item.tag_links = [
                    NewsTag(category_id=existing_cats[t].id)
                    for t in nl.get("tags", [])[:2]
                    if t in existing_cats and existing_cats[t].id != cat_obj.id
                ]
                session.add(nl_item)
                existing_urls.add(nl["article_url"])
            session.flush()

        # 4b. Guarantee any newly added category (e.g. Tourism & Heritage) reaches >= 60 items
        existing_urls_cat = set(session.execute(select(News.article_url)).scalars().all())
        selected_districts_cat, _ = _select_target_districts(all_districts)
        min_d_cat, max_d_cat = get_rolling_5yr_window()
        total_days_cat = (max_d_cat - min_d_cat).days
        now_cat = utcnow()
        rng_cat = random.Random(20261127)
        for cat in cat_list:
            c_cnt = session.execute(
                select(func.count(News.id)).where(
                    News.status == "published",
                    News.primary_category_id == cat.id,
                )
            ).scalar_one()
            if c_cnt < 60 and cat.name in CATEGORY_TEMPLATES:
                templates = CATEGORY_TEMPLATES[cat.name]
                need = 60 - c_cnt
                for seq in range(need):
                    dist = selected_districts_cat[seq % len(selected_districts_cat)]
                    tpl_title, tpl_summary, place_types, sec_tag_names = templates[seq % len(templates)]
                    pub_date = min_d_cat + timedelta(days=rng_cat.randint(0, max(1, total_days_cat)))
                    created_at = now_cat - timedelta(days=rng_cat.randint(1, 45))
                    place_label = place_types[rng_cat.randrange(len(place_types))]
                    place_name = f"{place_label}, {dist.name}"
                    lat = round(dist.latitude + rng_cat.uniform(-0.02, 0.02), 5)
                    lon = round(dist.longitude + rng_cat.uniform(-0.02, 0.02), 5)
                    sample_url = f"sample://malaysia-news/v4/{dist.boundary_ref}/{cat.id}/{seq + 1}"
                    if sample_url in existing_urls_cat:
                        continue
                    item = News(
                        title=tpl_title.format(district=dist.name, state=dist.state, place=place_name)[:300],
                        summary=tpl_summary.format(district=dist.name, state=dist.state, place=place_name),
                        published_date=pub_date,
                        primary_category_id=cat.id,
                        district_id=dist.id,
                        place_name=place_name,
                        latitude=lat,
                        longitude=lon,
                        location_accuracy="place",
                        source_name=SOURCES[seq % len(SOURCES)],
                        article_url=sample_url,
                        view_count=0,
                        is_sample=True,
                        classification_confidence=round(rng_cat.uniform(0.82, 0.96), 2),
                        status="published",
                        created_at=created_at,
                        updated_at=created_at,
                    )
                    item.tag_links = [
                        NewsTag(category_id=existing_cats[tn].id)
                        for tn in sec_tag_names[:2]
                        if tn in existing_cats and existing_cats[tn].id != cat.id
                    ]
                    session.add(item)
                    existing_urls_cat.add(sample_url)
                    added_news += 1
                session.flush()

        # 6. Seed initial import_log entry
        log_count = session.execute(select(func.count(ImportLog.id))).scalar_one()
        if log_count == 0:
            now = utcnow()
            session.add(ImportLog(
                started_at=now - timedelta(minutes=7),
                finished_at=now - timedelta(minutes=6),
                source="Initial Archive Seed (1,170 Sample Items · 13 Categories)",
                fetched_count=added_news + len(NEEDS_LOCATION_SAMPLES),
                added_count=added_news,
                skipped_count=0,
                needs_location_count=len(NEEDS_LOCATION_SAMPLES),
                error_message=None,
            ))
            session.flush()

        # 7. Seed realistic anonymous views & searches (including food & general queries)
        view_total = session.execute(select(func.count(View.id))).scalar_one()
        search_total = session.execute(select(func.count(Search.id))).scalar_one()

        if view_total == 0 or force_activity:
            rng = random.Random(20261127)
            now = utcnow()
            published_items = session.execute(
                select(News)
                .where(News.status == "published")
                .order_by(News.created_at.desc(), News.id.desc())
                .limit(130)
            ).scalars().all()

            for rank, item in enumerate(published_items):
                if rank < 14:
                    c24 = rng.randint(15, 44)
                    p24 = rng.randint(3, 10)
                    older = rng.randint(6, 18)
                elif rank < 50:
                    c24 = rng.randint(3, 12)
                    p24 = rng.randint(2, 8)
                    older = rng.randint(4, 15)
                else:
                    c24 = rng.randint(0, 3)
                    p24 = rng.randint(0, 3)
                    older = rng.randint(1, 8)

                for _ in range(c24):
                    session.add(View(news_id=item.id, viewed_at=now - timedelta(minutes=rng.randint(5, 1380))))
                for _ in range(p24):
                    session.add(View(news_id=item.id, viewed_at=now - timedelta(hours=rng.randint(25, 47))))
                for _ in range(older):
                    session.add(View(news_id=item.id, viewed_at=now - timedelta(days=rng.randint(3, 27))))

                item.view_count = c24 + p24 + older
            session.flush()

        if search_total == 0 or force_activity:
            rng = random.Random(20261128)
            now = utcnow()
            district_by_name = {
                (d.name.lower(), d.state.lower()): d.id for d in all_districts
            }

            def did(name, state):
                return district_by_name.get((name.lower(), state.lower()))

            seed_searches = [
                ("flood", did("Klang", "Selangor"), 23, 6, 14),
                ("nasi lemak", did("Timur Laut", "Pulau Pinang"), 20, 5, 13),
                ("satay", did("Ulu Langat", "Selangor"), 17, 4, 10),
                ("mukbang", did("W.P. Kuala Lumpur", "W.P. Kuala Lumpur"), 15, 4, 9),
                ("startup", did("Petaling", "Selangor"), 14, 5, 11),
                ("football", did("Johor Bahru", "Johor"), 13, 5, 10),
                ("laksa", did("Kuching", "Sarawak"), 12, 3, 8),
                ("durian", did("Raub", "Pahang"), 10, 2, 7),
                ("kuih", did("Melaka Tengah", "Melaka"), 9, 2, 6),
                ("food inflation", None, 11, 3, 8),
                ("flood", None, 13, 4, 9),
            ]
            for kw, d_id, c24, p24, old in seed_searches:
                for _ in range(c24):
                    session.add(Search(keyword=kw, district_id=d_id, searched_at=now - timedelta(minutes=rng.randint(8, 1400))))
                for _ in range(p24):
                    session.add(Search(keyword=kw, district_id=d_id, searched_at=now - timedelta(hours=rng.randint(25, 47))))
                for _ in range(old):
                    session.add(Search(keyword=kw, district_id=d_id, searched_at=now - timedelta(days=rng.randint(3, 25))))
            session.flush()

        total_d = session.execute(select(func.count(District.id))).scalar_one()
        total_pub = session.execute(select(func.count(News.id)).where(News.status == "published")).scalar_one()
        total_nl = session.execute(select(func.count(News.id)).where(News.status == "needs_location")).scalar_one()
        total_v = session.execute(select(func.count(View.id))).scalar_one()
        total_s = session.execute(select(func.count(Search.id))).scalar_one()

    rebuild_fts_index()
    print(
        f"Seed complete: {total_d} districts (+{added_districts}), 3 groups, 13 categories, "
        f"{total_pub} published news (+{added_news}), {total_nl} needs_location, "
        f"{total_v} views, {total_s} searches."
    )


if __name__ == "__main__":
    seed_database()
