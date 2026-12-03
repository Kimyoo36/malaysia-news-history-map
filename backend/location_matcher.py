"""3-tier Malaysian location matching engine, 13-category auto-classifier (with
secondary tags & confidence), and clean summarizer."""
import html
import re
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.geo_reader import (
    DistrictPolygonIndex,
    fetch_article_lead_text,
    geocode_malaysia_place,
)
from backend.models import District

# Curated gazetteer of Malaysian exact places, landmarks, hawker hubs, markets & towns ->
# (canonical place_name, district_name, state, lat, lon, accuracy)
MALAYSIA_PLACES: List[Tuple[str, str, str, float, float, str]] = [
    # National institutions & Kuala Lumpur landmarks
    ("Dewan Rakyat", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1489, 101.6789, "exact"),
    ("Dewan Negara", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1489, 101.6789, "exact"),
    ("Bursa Malaysia", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1485, 101.7016, "exact"),
    ("Bank Negara", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1536, 101.6914, "exact"),
    ("Bukit Aman", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1445, 101.6889, "exact"),
    ("Jalan Alor", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1456, 101.7088, "exact"),
    ("Petaling Street", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1444, 101.6976, "exact"),
    ("Taman Connaught", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.0815, 101.7376, "place"),
    ("Bukit Jalil", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.0547, 101.6914, "exact"),
    ("KLCC", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1579, 101.7116, "exact"),
    ("Petronas Twin Towers", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1579, 101.7116, "exact"),
    ("Bukit Bintang", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1466, 101.7110, "place"),
    ("Cheras", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1068, 101.7259, "place"),
    ("Bangsar", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1292, 101.6784, "place"),
    ("Mont Kiara", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1698, 101.6515, "place"),
    ("Kepong", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.2140, 101.6356, "place"),
    ("Setapak", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1977, 101.7145, "place"),
    ("Wangsa Maju", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.2038, 101.7367, "place"),
    ("Sentul", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1856, 101.6930, "place"),
    ("Brickfields", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1319, 101.6870, "place"),
    ("KL Sentral", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1341, 101.6860, "exact"),
    ("Parliament House", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1489, 101.6789, "exact"),
    ("Dataran Merdeka", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1488, 101.6936, "exact"),
    ("Universiti Malaya", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1209, 101.6538, "exact"),
    ("Masjid Jamek", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1490, 101.6959, "exact"),
    ("Kampung Baru", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1642, 101.7037, "place"),
    ("Titiwangsa", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1778, 101.7068, "place"),
    ("Seputeh", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1128, 101.6805, "place"),
    ("Lembah Pantai", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1156, 101.6634, "place"),
    ("Chow Kit", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1669, 101.6987, "place"),
    ("Pudu", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1355, 101.7124, "place"),
    ("REXKL", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.1422, 101.6982, "exact"),
    ("Taman Danau Desa", "W.P. Kuala Lumpur", "W.P. Kuala Lumpur", 3.0994, 101.6852, "place"),
    ("Damansara Utama", "Petaling", "Selangor", 3.1365, 101.6214, "place"),
    ("Kota Damansara", "Petaling", "Selangor", 3.1516, 101.5882, "place"),
    # Selangor
    ("SS2", "Petaling", "Selangor", 3.1173, 101.6223, "place"),
    ("SS15", "Petaling", "Selangor", 3.0764, 101.5867, "place"),
    ("Shah Alam", "Petaling", "Selangor", 3.0738, 101.5183, "place"),
    ("Petaling Jaya", "Petaling", "Selangor", 3.1073, 101.6067, "place"),
    ("Subang Jaya", "Petaling", "Selangor", 3.0438, 101.5806, "place"),
    ("Sunway", "Petaling", "Selangor", 3.0671, 101.6039, "place"),
    ("Puchong", "Petaling", "Selangor", 3.0220, 101.6169, "place"),
    ("Damansara", "Petaling", "Selangor", 3.1578, 101.6130, "place"),
    ("Sungai Buloh", "Petaling", "Selangor", 3.2089, 101.5809, "place"),
    ("Port Klang", "Klang", "Selangor", 3.0005, 101.3910, "place"),
    ("Taman Sri Muda", "Klang", "Selangor", 3.0258, 101.5194, "exact"),
    ("Kapar", "Klang", "Selangor", 3.1380, 101.3728, "place"),
    ("Meru", "Klang", "Selangor", 3.1364, 101.4418, "place"),
    ("Cyberjaya", "Sepang", "Selangor", 2.9213, 101.6559, "place"),
    ("KLIA", "Sepang", "Selangor", 2.7456, 101.7072, "exact"),
    ("Dengkil", "Sepang", "Selangor", 2.8602, 101.6789, "place"),
    ("Kajang", "Ulu Langat", "Selangor", 2.9935, 101.7874, "place"),
    ("Bangi", "Ulu Langat", "Selangor", 2.9616, 101.7582, "place"),
    ("Ampang", "Ulu Langat", "Selangor", 3.1490, 101.7625, "place"),
    ("Semenyih", "Ulu Langat", "Selangor", 2.9516, 101.8430, "place"),
    ("Rawang", "Gombak", "Selangor", 3.3213, 101.5767, "place"),
    ("Batu Caves", "Gombak", "Selangor", 3.2379, 101.6840, "exact"),
    ("Selayang", "Gombak", "Selangor", 3.2500, 101.6500, "place"),
    ("Banting", "Kuala Langat", "Selangor", 2.8136, 101.5019, "place"),
    ("Kuala Kubu Bharu", "Ulu Selangor", "Selangor", 3.5637, 101.6584, "place"),
    ("Hulu Selangor", "Ulu Selangor", "Selangor", 3.5637, 101.6584, "place"),
    ("Fraser's Hill", "Raub", "Pahang", 3.7119, 101.7366, "exact"),
    ("Bukit Fraser", "Raub", "Pahang", 3.7119, 101.7366, "exact"),
    ("Sekinchan", "Sabak Bernam", "Selangor", 3.5048, 101.1021, "place"),
    ("Broga", "Ulu Langat", "Selangor", 2.9383, 101.9016, "place"),
    # Putrajaya & Labuan
    ("Perdana Putra", "W.P. Putrajaya", "W.P. Putrajaya", 2.9383, 101.6918, "exact"),
    ("Putrajaya", "W.P. Putrajaya", "W.P. Putrajaya", 2.9264, 101.6964, "place"),
    ("Labuan", "W.P. Labuan", "W.P. Labuan", 5.2831, 115.2308, "place"),
    # Johor
    ("Iskandar Puteri", "Johor Bahru", "Johor", 1.4235, 103.6499, "place"),
    ("Pasir Gudang", "Johor Bahru", "Johor", 1.4703, 103.9030, "place"),
    ("Skudai", "Johor Bahru", "Johor", 1.5374, 103.6578, "place"),
    ("Larkin", "Johor Bahru", "Johor", 1.4952, 103.7429, "place"),
    ("Senai", "Kulai", "Johor", 1.6006, 103.6419, "place"),
    ("Desaru", "Kota Tinggi", "Johor", 1.5474, 104.2643, "place"),
    ("Pengerang", "Kota Tinggi", "Johor", 1.3688, 104.1157, "place"),
    ("Kukup", "Pontian", "Johor", 1.3266, 103.4463, "place"),
    ("Pagoh", "Muar", "Johor", 2.1489, 102.7711, "place"),
    ("Yong Peng", "Batu Pahat", "Johor", 2.0136, 103.0659, "place"),
    # Pulau Pinang
    ("George Town", "Timur Laut", "Pulau Pinang", 5.4141, 100.3288, "place"),
    ("Chulia Street", "Timur Laut", "Pulau Pinang", 5.4176, 100.3364, "exact"),
    ("Penang Road", "Timur Laut", "Pulau Pinang", 5.4172, 100.3309, "exact"),
    ("Komtar", "Timur Laut", "Pulau Pinang", 5.4145, 100.3297, "exact"),
    ("Gurney Drive", "Timur Laut", "Pulau Pinang", 5.4375, 100.3106, "exact"),
    ("Bayan Lepas", "Barat Daya", "Pulau Pinang", 5.2946, 100.2659, "place"),
    ("Balik Pulau", "Barat Daya", "Pulau Pinang", 5.3521, 100.2392, "place"),
    ("Teluk Bahang", "Barat Daya", "Pulau Pinang", 5.4584, 100.2130, "place"),
    ("Butterworth", "Seberang Perai Utara", "Pulau Pinang", 5.3991, 100.3638, "place"),
    ("Bukit Mertajam", "Seberang Perai Tengah", "Pulau Pinang", 5.3630, 100.4667, "place"),
    ("Perai", "Seberang Perai Tengah", "Pulau Pinang", 5.3834, 100.3917, "place"),
    ("Batu Kawan", "Seberang Perai Selatan", "Pulau Pinang", 5.2650, 100.4366, "place"),
    ("Nibong Tebal", "Seberang Perai Selatan", "Pulau Pinang", 5.1658, 100.4779, "place"),
    # Perak
    ("Ipoh", "Kinta", "Perak", 4.5975, 101.0901, "place"),
    ("Batu Gajah", "Kinta", "Perak", 4.4692, 101.0411, "place"),
    ("Taiping", "Larut Dan Matang", "Perak", 4.8500, 100.7333, "place"),
    ("Lumut", "Manjung", "Perak", 4.2323, 100.6298, "place"),
    ("Sitiawan", "Manjung", "Perak", 4.2168, 100.6996, "place"),
    ("Pangkor", "Manjung", "Perak", 4.2216, 100.5567, "place"),
    ("Teluk Intan", "Hilir Perak", "Perak", 4.0224, 101.0213, "place"),
    ("Tanjung Malim", "Muallim", "Perak", 3.6815, 101.5213, "place"),
    ("Tapah", "Batang Padang", "Perak", 4.1976, 101.2630, "place"),
    ("Gerik", "Hulu Perak", "Perak", 5.4267, 101.1328, "place"),
    ("Parit Buntar", "Kerian", "Perak", 5.1267, 100.4932, "place"),
    # Kedah & Perlis
    ("Alor Setar", "Kota Setar", "Kedah", 6.1248, 100.3678, "place"),
    ("Pekan Rabu", "Kota Setar", "Kedah", 6.1184, 100.3685, "exact"),
    ("Sungai Petani", "Kuala Muda", "Kedah", 5.6470, 100.4877, "place"),
    ("Jitra", "Kubang Pasu", "Kedah", 6.2681, 100.4217, "place"),
    ("Changlun", "Kubang Pasu", "Kedah", 6.4337, 100.4288, "place"),
    ("Kuah", "Langkawi", "Kedah", 6.3265, 99.8432, "place"),
    ("Kangar", "Perlis", "Perlis", 6.4414, 100.1986, "place"),
    ("Arau", "Perlis", "Perlis", 6.4297, 100.2698, "place"),
    ("Padang Besar", "Perlis", "Perlis", 6.6634, 100.3216, "place"),
    # Negeri Sembilan & Melaka
    ("Pasar Besar Seremban", "Seremban", "Negeri Sembilan", 2.7297, 101.9381, "exact"),
    ("Nilai", "Seremban", "Negeri Sembilan", 2.8152, 101.7972, "place"),
    ("Senawang", "Seremban", "Negeri Sembilan", 2.6978, 101.9765, "place"),
    ("Paroi", "Seremban", "Negeri Sembilan", 2.7259, 101.9912, "place"),
    ("Bahau", "Jempol", "Negeri Sembilan", 2.8079, 102.4049, "place"),
    ("Jonker Walk", "Melaka Tengah", "Melaka", 2.1951, 102.2481, "exact"),
    ("Bandar Hilir", "Melaka Tengah", "Melaka", 2.1912, 102.2496, "place"),
    ("Ayer Keroh", "Melaka Tengah", "Melaka", 2.2752, 102.2804, "place"),
    ("Melaka City", "Melaka Tengah", "Melaka", 2.1896, 102.2501, "place"),
    ("Masjid Tanah", "Alor Gajah", "Melaka", 2.3504, 102.1101, "place"),
    # Pahang, Terengganu, Kelantan
    ("Gebeng", "Kuantan", "Pahang", 3.9721, 103.3822, "place"),
    ("Cherating", "Kuantan", "Pahang", 4.1258, 103.3917, "place"),
    ("Genting Highlands", "Bentong", "Pahang", 3.4236, 101.7932, "exact"),
    ("Bukit Tinggi", "Bentong", "Pahang", 3.3504, 101.8387, "place"),
    ("Brinchang", "Cameron Highlands", "Pahang", 4.4926, 101.3894, "place"),
    ("Tanah Rata", "Cameron Highlands", "Pahang", 4.4718, 101.3767, "place"),
    ("Taman Negara", "Jerantut", "Pahang", 4.3853, 102.4050, "exact"),
    ("Mentakab", "Temerloh", "Pahang", 3.4854, 102.3484, "place"),
    ("Pasar Payang", "Kuala Terengganu", "Terengganu", 5.3358, 103.1364, "exact"),
    ("Masjid Kristal", "Kuala Terengganu", "Terengganu", 5.3225, 103.1205, "exact"),
    ("Pulau Redang", "Kuala Nerus", "Terengganu", 5.7844, 103.0069, "exact"),
    ("Pulau Perhentian", "Besut", "Terengganu", 5.9044, 102.7429, "exact"),
    ("Pulau Tioman", "Rompin", "Pahang", 2.7902, 104.1698, "exact"),
    ("Lembah Bujang", "Kuala Muda", "Kedah", 5.7368, 100.4143, "exact"),
    ("Penang Hill", "Timur Laut", "Pulau Pinang", 5.4246, 100.2689, "exact"),
    ("Bukit Bendera", "Timur Laut", "Pulau Pinang", 5.4246, 100.2689, "exact"),
    ("Kek Lok Si", "Timur Laut", "Pulau Pinang", 5.3995, 100.2737, "exact"),
    ("A Famosa", "Melaka Tengah", "Melaka", 2.1918, 102.2504, "exact"),
    ("Kellie's Castle", "Kinta", "Perak", 4.4748, 101.0878, "exact"),
    ("Royal Belum", "Hulu Perak", "Perak", 5.6500, 101.3667, "exact"),
    ("Kuching Waterfront", "Kuching", "Sarawak", 1.5594, 110.3460, "exact"),
    ("Semenggoh", "Kuching", "Sarawak", 1.3999, 110.3248, "exact"),
    ("Chukai", "Kemaman", "Terengganu", 4.2332, 103.4220, "place"),
    ("Kerteh", "Kemaman", "Terengganu", 4.5141, 103.4483, "place"),
    ("Gong Badak", "Kuala Nerus", "Terengganu", 5.3832, 103.0819, "place"),
    ("Jerteh", "Besut", "Terengganu", 5.7336, 102.4897, "place"),
    ("Pasar Siti Khadijah", "Kota Bharu", "Kelantan", 6.1264, 102.2389, "exact"),
    ("Pengkalan Chepa", "Kota Bharu", "Kelantan", 6.1666, 102.2932, "place"),
    ("Rantau Panjang", "Pasir Mas", "Kelantan", 6.0211, 101.9756, "place"),
    # Sabah (including sub-districts & smaller towns)
    ("Bingkor", "Keningau", "Sabah", 5.4017, 116.1778, "place"),
    ("Sook", "Keningau", "Sabah", 5.1583, 116.4530, "place"),
    ("Dalit", "Keningau", "Sabah", 4.9167, 116.3833, "place"),
    ("Apin-Apin", "Keningau", "Sabah", 5.4667, 116.2500, "place"),
    ("Menumbok", "Kuala Penyu", "Sabah", 5.3025, 115.3672, "place"),
    ("Membakut", "Beaufort", "Sabah", 5.4689, 115.7969, "place"),
    ("Bongawan", "Papar", "Sabah", 5.5378, 115.8533, "place"),
    ("Kimanis", "Papar", "Sabah", 5.6167, 115.8833, "place"),
    ("Tamparuli", "Tuaran", "Sabah", 6.1333, 116.2667, "place"),
    ("Kiulu", "Tuaran", "Sabah", 6.0636, 116.2842, "place"),
    ("Menggatal", "Kota Kinabalu", "Sabah", 6.0219, 116.1536, "place"),
    ("Telipok", "Kota Kinabalu", "Sabah", 6.0872, 116.1972, "place"),
    ("Matunggong", "Kudat", "Sabah", 6.6667, 116.7333, "place"),
    ("Likas", "Kota Kinabalu", "Sabah", 5.9912, 116.0992, "place"),
    ("Sepanggar", "Kota Kinabalu", "Sabah", 6.0717, 116.1202, "place"),
    ("Gaya Street", "Kota Kinabalu", "Sabah", 5.9837, 116.0772, "exact"),
    ("Inanam", "Kota Kinabalu", "Sabah", 5.9936, 116.1325, "place"),
    ("Kundasang", "Ranau", "Sabah", 5.9844, 116.5789, "place"),
    ("Kinabalu Park", "Ranau", "Sabah", 6.0046, 116.5427, "exact"),
    ("Sepilok", "Sandakan", "Sabah", 5.8644, 117.9488, "exact"),
    ("Donggongon", "Penampang", "Sabah", 5.9102, 116.1038, "place"),
    ("Mabul", "Semporna", "Sabah", 4.2456, 118.6317, "exact"),
    ("Sipadan", "Semporna", "Sabah", 4.1150, 118.6287, "exact"),
    ("Pasar Tanjung", "Tawau", "Sabah", 4.2448, 117.8825, "exact"),
    # Sarawak
    ("Petra Jaya", "Kuching", "Sarawak", 1.5861, 110.3547, "place"),
    ("Santubong", "Kuching", "Sarawak", 1.7160, 110.3266, "place"),
    ("Bako", "Kuching", "Sarawak", 1.7167, 110.4667, "exact"),
    ("Kota Samarahan", "Samarahan", "Sarawak", 1.4596, 110.4988, "place"),
    ("UNIMAS", "Samarahan", "Sarawak", 1.4648, 110.4272, "exact"),
    ("Permyjaya", "Miri", "Sarawak", 4.4622, 114.0345, "place"),
    ("Lutong", "Miri", "Sarawak", 4.4667, 114.0000, "place"),
    ("Niah", "Subis", "Sarawak", 3.8167, 113.7833, "place"),
    ("Kidurong", "Bintulu", "Sarawak", 3.2667, 113.0667, "place"),
    ("Similajau", "Bintulu", "Sarawak", 3.3472, 113.1594, "exact"),
    ("Bario", "Marudi", "Sarawak", 3.7364, 115.4658, "place"),
    ("Mulu", "Marudi", "Sarawak", 4.0439, 114.8124, "exact"),
]

DISTRICT_ALIASES: Dict[str, Tuple[str, str]] = {
    "kuala lumpur": ("W.P. Kuala Lumpur", "W.P. Kuala Lumpur"),
    "putrajaya": ("W.P. Putrajaya", "W.P. Putrajaya"),
    "labuan": ("W.P. Labuan", "W.P. Labuan"),
    "kl": ("W.P. Kuala Lumpur", "W.P. Kuala Lumpur"),
    "pj": ("Petaling", "Selangor"),
    "jb": ("Johor Bahru", "Johor"),
    "kk": ("Kota Kinabalu", "Sabah"),
    "hulu langat": ("Ulu Langat", "Selangor"),
    "hulu selangor": ("Ulu Selangor", "Selangor"),
}

# State-wide (Negeri) match patterns — used ONLY when no specific district/place is mentioned
# so state-level news is cleanly separated from individual districts (district != state)!
STATE_WIDE_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("Johor", re.compile(r"\b(johor|johorean|johoreans)\b", re.I)),
    ("Kedah", re.compile(r"\b(kedah|kedahan|kedahans)\b", re.I)),
    ("Kelantan", re.compile(r"\b(kelantan|kelantanese)\b", re.I)),
    ("Melaka", re.compile(r"\b(melaka|malacca|malaccan)\b", re.I)),
    ("Negeri Sembilan", re.compile(r"\b(negeri sembilan|n\.?\s*sembilan)\b", re.I)),
    ("Pahang", re.compile(r"\b(pahang)\b", re.I)),
    ("Perak", re.compile(r"\b(perak|perakian)\b", re.I)),
    ("Perlis", re.compile(r"\b(perlis)\b", re.I)),
    ("Pulau Pinang", re.compile(r"\b(pulau pinang|penang|penangite|penangites)\b", re.I)),
    ("Sabah", re.compile(r"\b(sabah|sabahan|sabahans)\b", re.I)),
    ("Sarawak", re.compile(r"\b(sarawak|sarawakian|sarawakians|s['’]wak)\b", re.I)),
    ("Selangor", re.compile(r"\b(selangor|selangorian|selangorians)\b", re.I)),
    ("Terengganu", re.compile(r"\b(terengganu|t['’]gganu)\b", re.I)),
]

# 14-category bilingual (EN + Bahasa Melayu) weighted keyword rules: (keyword, weight)
CATEGORY_RULES: Dict[str, List[Tuple[str, float]]] = {
    # Group A: General news
    "Sports": [
        ("football", 2.0), ("badminton", 2.0), ("hockey", 1.8), ("stadium", 1.6),
        ("olympic", 1.8), ("marathon", 1.8), ("league", 1.5), ("athlete", 1.8),
        ("coach", 1.4), ("tournament", 1.8), ("championship", 1.8), ("afc", 1.6),
        ("harimau malaya", 2.4), ("swimmer", 1.8), ("cycling", 1.6), ("rugby", 1.8),
        ("squash", 1.8), ("futsal", 1.8), ("sepak takraw", 2.4), ("sport", 1.4),
        ("sukma", 2.4), ("fam ", 1.8), ("bam ", 1.8), ("goal", 1.2), ("match", 1.2),
        # Bahasa Melayu
        ("bola sepak", 2.4), ("sukan", 2.0), ("atlet", 2.0), ("kejohanan", 2.0),
        ("jurulatih", 1.8), ("pingat", 1.8), ("liga super", 2.4), ("perlawanan", 1.8),
    ],
    "Transport & Infrastructure": [
        ("lrt", 2.8), ("lrt3", 2.8), ("mrt", 2.8), ("mrt3", 2.8), ("ktm", 2.6), ("ktmb", 2.8),
        ("ets train", 2.8), ("rts link", 3.0), ("ecrl", 3.0), ("pan borneo", 3.0),
        ("highway", 2.6), ("expressway", 2.6), ("toll plaza", 2.6), ("toll rate", 2.6),
        ("bridge", 2.4), ("flyover", 2.6), ("interchange", 2.4), ("road upgrade", 2.6),
        ("road widening", 2.6), ("traffic jam", 2.4), ("congestion", 2.2),
        ("airport", 2.6), ("klia", 2.8), ("airline", 2.4), ("airlines", 2.4), ("flight", 2.2), ("flights", 2.2),
        ("malaysia airlines", 2.8), ("airasia", 2.6), ("batik air", 2.6), ("firefly", 2.2),
        ("seaport", 2.6), ("port klang", 2.4), ("ferry", 2.6), ("jetty", 2.4),
        ("feeder bus", 2.6), ("stage bus", 2.6), ("rapidkl", 2.8), ("rapid penang", 2.8),
        ("prasarana", 2.8), ("commuter train", 2.8), ("railway", 2.6), ("rail line", 2.6),
        ("infrastructure", 2.8), ("public transport", 3.0), ("transit hub", 2.6),
        ("commuter", 2.4), ("train station", 2.6), ("bus terminal", 2.6),
        ("water pipe", 2.6), ("water supply", 2.4), ("power grid", 2.8), ("substation", 2.6),
        ("power supply", 2.8), ("power outage", 2.8), ("power restoration", 2.8), ("blackout", 2.8),
        ("electricity", 2.6), ("sabah electricity", 3.0), ("tenaga nasional", 3.0), ("transmission line", 2.8),
        ("broadband", 2.4), ("5g network", 2.6), ("fibre optic", 2.6), ("drainage", 2.2),
        ("plus highway", 2.8), ("west coast expressway", 2.8), ("suke", 2.4), ("dash highway", 2.6),
        ("ev charger", 2.6), ("charging station", 2.4), ("road accident", 2.4), ("crash", 2.0),
        # Bahasa Melayu
        ("pengangkutan", 2.8), ("pengangkutan awam", 3.0), ("infrastruktur", 2.8),
        ("lebuhraya", 2.8), ("lebuh raya", 2.8), ("jambatan", 2.6), ("jalan raya", 2.4),
        ("plaza tol", 2.6), ("lapangan terbang", 2.8), ("pelabuhan", 2.6), ("feri", 2.6),
        ("jeti", 2.4), ("bas henti-henti", 2.6), ("kereta api", 2.8), ("tren", 2.6), ("stesen", 2.0),
        ("kesesakan", 2.2), ("trafik", 2.2), ("penerbangan", 2.6), ("pembinaan", 2.0),
        ("paip air", 2.6), ("saliran", 2.4), ("empangan", 2.4),
        ("bekalan elektrik", 2.8), ("talian hantar", 2.8), ("kemalangan", 2.4), ("terbabas", 2.4), ("lori", 2.0),
    ],
    "Entrepreneurship": [
        ("startup", 2.6), ("startups", 2.6), ("founder", 2.2), ("founders", 2.2),
        ("venture capital", 2.4), ("seed funding", 2.4), ("incubator", 2.2),
        ("accelerator", 2.0), ("micro-business", 2.2), ("small business", 2.2),
        ("entrepreneur", 2.5), ("entrepreneurs", 2.5), ("sme", 1.9), ("msme", 2.2),
        ("agritech", 2.2), ("fintech", 2.2), ("co-working", 1.8), ("bootstrapped", 2.0),
        ("grant", 1.4), ("digitalisation", 1.6),
        # Bahasa Melayu
        ("usahawan", 2.6), ("keusahawanan", 2.6), ("pmks", 2.4), ("iks", 2.2),
        ("peniaga kecil", 2.2), ("pemula", 2.0), ("geran perniagaan", 2.4),
    ],
    "Education": [
        ("university", 2.2), ("universiti", 2.4), ("school", 1.9), ("student", 1.7),
        ("teacher", 1.9), ("campus", 1.9), ("stem", 2.0), ("tvet", 2.4),
        ("scholarship", 2.2), ("library", 1.8), ("curriculum", 2.2), ("education", 2.0),
        ("spm", 2.2), ("stpm", 2.2), ("college", 1.8), ("academy", 1.6), ("fellowship", 1.6),
        ("tuition", 1.8), ("literacy", 2.0), ("uitm", 2.2), ("unimas", 2.2), ("ums ", 2.0),
        # Bahasa Melayu
        ("sekolah", 2.2), ("pelajar", 2.0), ("murid", 2.0), ("guru", 2.0),
        ("pendidikan", 2.2), ("biasiswa", 2.2), ("kampus", 2.0), ("peperiksaan", 2.0),
        ("kpm", 2.2), ("ipt", 2.0), ("ipta", 2.2), ("kolej", 1.8),
    ],
    "Environment": [
        ("flood", 2.4), ("floods", 2.4), ("river", 1.6), ("forest", 1.8), ("mangrove", 2.5),
        ("coral", 2.2), ("climate", 2.0), ("pollution", 2.2), ("landslide", 2.4),
        ("wildlife", 2.2), ("conservation", 2.2), ("solar", 1.6), ("renewable", 2.0),
        ("plastic", 1.6), ("watershed", 2.2), ("rainforest", 2.4), ("monsoon", 2.0),
        ("biodiversity", 2.2), ("turtle", 1.9), ("haze", 2.2), ("air quality", 2.2),
        ("erosion", 2.2), ("water supply", 1.8), ("rainfall", 2.0), ("storm", 2.0),
        ("fallen tree", 3.0), ("uprooted", 2.8), ("tree fell", 2.8), ("strong winds", 2.4),
        ("thunderstorm", 2.4), ("fire and rescue", 2.6), ("flash flood", 2.8), ("siren", 1.8),
        ("fire", 1.6), ("bomba", 2.2), ("evacuat", 2.2), ("relief centre", 2.4),
        # Bahasa Melayu
        ("banjir", 2.6), ("tanah runtuh", 2.6), ("sungai", 1.6), ("hutan", 2.0),
        ("pencemaran", 2.4), ("alam sekitar", 2.6), ("monsun", 2.2), ("hujan lebat", 2.4),
        ("hidupan liar", 2.4), ("jerebu", 2.4), ("pps", 2.2), ("mangsa banjir", 2.6),
        ("pokok tumbang", 3.0), ("ribut", 2.2), ("angin kencang", 2.4), ("hanyut", 2.4), ("terjunam", 2.2),
        ("kebakaran", 2.0), ("cuaca", 1.8), ("hakisan", 2.2),
    ],
    # Group B: Food, Culture & Tourism
    "Lifestyle / Culture": [
        ("mukbang", 2.8), ("dining trend", 2.6), ("food trend", 2.4), ("viral food", 2.4),
        ("food video", 2.2), ("restaurant review", 2.6), ("cafe hopping", 2.4),
        ("cultural food", 2.4), ("culinary tradition", 2.4), ("heritage cuisine", 2.2),
        ("food festival", 2.2), ("ramadan bazaar", 2.4), ("bazaar", 1.6),
        ("lifestyle", 1.8), ("artisan coffee", 2.0), ("tradition", 1.6), ("culture", 1.7),
        ("batik", 2.2), ("songket", 2.4), ("craft", 1.6), ("festival", 1.5),
        ("hari raya", 2.0), ("kaamatan", 2.4), ("gawai", 2.4), ("deepavali", 2.0),
        # Bahasa Melayu
        ("budaya", 2.2), ("tradisi", 2.0), ("gaya hidup", 2.2), ("seni", 1.8),
        ("bazar ramadan", 2.4), ("perayaan", 1.8), ("adat", 1.8),
    ],
    "Food & Drink / Dining": [
        ("nasi lemak", 2.6), ("satay", 2.5), ("laksa", 2.6), ("char kuey teow", 2.8),
        ("roti canai", 2.6), ("rendang", 2.4), ("hawker", 2.4), ("street food", 2.6),
        ("recipe", 2.5), ("recipes", 2.5), ("eatery", 2.4), ("eateries", 2.4),
        ("kopitiam", 2.6), ("mamak", 2.4), ("culinary guide", 2.6), ("kuih", 2.4),
        ("noodle", 2.0), ("noodles", 2.0), ("dining", 1.8), ("stall", 1.8),
        ("dish", 1.6), ("chef", 1.9), ("menu", 1.6), ("coffee", 1.7), ("tea house", 2.0),
        ("durian", 2.2), ("catering", 1.6), ("bakery", 2.0), ("dim sum", 2.4),
        ("restaurant", 1.8), ("cafe", 1.8), ("food", 1.4),
        # Bahasa Melayu
        ("makanan", 2.2), ("restoran", 2.2), ("gerai", 2.0), ("warung", 2.4),
        ("resipi", 2.6), ("masakan", 2.2), ("juadah", 2.4), ("kopi", 1.8),
        ("penjaja", 2.2), ("pasar malam", 2.2), ("halal", 1.6),
    ],
    "Health & Wellness": [
        ("nutrition", 2.6), ("nutritional", 2.6), ("diet", 2.2), ("diets", 2.2),
        ("superfood", 2.8), ("superfoods", 2.8), ("wellness", 2.2), ("sugar intake", 2.5),
        ("sodium", 2.2), ("cholesterol", 2.4), ("diabetes", 2.4), ("obesity", 2.4),
        ("probiotic", 2.4), ("antioxidant", 2.4), ("plant-based", 2.0), ("ulcer", 1.8),
        ("dietitian", 2.6), ("nutritionist", 2.6), ("ingredient", 1.6), ("healthy eating", 2.5),
        ("medical effect", 2.4), ("gut health", 2.6), ("hospital", 1.8), ("clinic", 1.8),
        ("health", 1.6), ("medical", 1.6), ("dengue", 2.4), ("vaccine", 2.0), ("mental health", 2.4),
        ("caregiver", 2.4), ("retirement home", 2.4), ("elderly care", 2.4), ("nursing home", 2.4),
        ("psychiatric", 2.2), ("food poisoning", 2.8), ("keracunan makanan", 2.8),
        # Bahasa Melayu
        ("kesihatan", 2.4), ("hospital", 1.8), ("klinik", 2.0), ("doktor", 1.8),
        ("penyakit", 2.2), ("denggi", 2.4), ("kkm", 2.2), ("rawatan", 2.0), ("pemakanan", 2.4),
    ],
    "Tourism & Heritage": [
        ("tourism", 2.8), ("tourist", 2.6), ("tourists", 2.6), ("visit malaysia", 3.0),
        ("heritage", 2.4), ("unesco", 2.6), ("attraction", 2.4), ("attractions", 2.4),
        ("ecotourism", 2.8), ("eco-tourism", 2.8), ("resort", 2.2), ("island", 1.6),
        ("beach", 1.6), ("museum", 2.2), ("landmark", 2.2), ("historic", 2.0),
        ("historical", 2.0), ("travel", 1.8), ("visitors", 1.7), ("homestay", 2.4),
        ("national park", 2.4), ("taman negara", 2.6), ("geopark", 2.6), ("waterfront", 2.0),
        ("skybridge", 2.4), ("highlands", 2.0), ("cave", 1.8), ("waterfall", 2.0),
        ("motac", 2.8), ("tourism malaysia", 3.0),
        # Bahasa Melayu
        ("pelancongan", 2.8), ("pelancong", 2.6), ("warisan", 2.6), ("muzium", 2.4),
        ("tarikan", 2.0), ("destinasi", 2.4), ("cuti-cuti", 2.6), ("inap desa", 2.4),
        ("pantai", 1.7), ("pulau", 1.6), ("air terjun", 2.2), ("sejarah", 2.0),
    ],
    # Group C: Entertainment and features
    "Entertainment / Pop Culture": [
        ("celebrity", 2.6), ("celebrities", 2.6), ("reality show", 2.8), ("cooking show", 2.8),
        ("pop culture", 2.6), ("viral challenge", 2.6), ("food challenge", 2.6),
        ("tiktok", 2.0), ("social media challenge", 2.5), ("influencer", 2.2),
        ("concert", 2.2), ("film", 1.8), ("movie", 1.9), ("drama series", 2.2),
        ("entertainment", 2.2), ("streaming show", 2.2), ("actor", 2.0), ("singer", 2.2),
        ("music", 1.6), ("album", 1.8), ("theatre", 2.0),
        # Bahasa Melayu
        ("hiburan", 2.4), ("artis", 2.4), ("penyanyi", 2.4), ("pelakon", 2.4),
        ("filem", 2.2), ("konsert", 2.4), ("drama", 2.0), ("muzik", 2.0),
    ],
    "Business": [
        ("restaurant chain", 2.8), ("fast food chain", 2.8), ("f&b industry", 2.8),
        ("f&b sector", 2.8), ("food inflation", 2.8), ("consumer spending", 2.6),
        ("cpi", 2.2), ("inflation", 2.2), ("retail sales", 2.4), ("franchise", 2.4),
        ("earnings", 2.2), ("quarterly revenue", 2.4), ("profit margin", 2.2),
        ("supply chain", 2.0), ("wholesale price", 2.2), ("food prices", 2.4),
        ("bursa", 2.4), ("share price", 2.4), ("ringgit", 1.8), ("export", 1.8),
        ("investment", 1.8), ("gdp", 2.2), ("economy", 1.8), ("bank negara", 2.2),
        ("reit", 2.2), ("dividend", 2.2), ("property", 1.6), ("manufacturing", 1.8),
        ("industry", 1.4), ("revenue", 1.8), ("profit", 1.8), ("trade", 1.5),
        # Bahasa Melayu
        ("ekonomi", 2.2), ("perniagaan", 2.2), ("pelaburan", 2.2), ("saham", 2.2),
        ("inflasi", 2.4), ("harga barang", 2.4), ("eksport", 2.0), ("industri", 1.8),
        ("pendapatan", 1.8), ("keuntungan", 2.0), ("syarikat", 1.5),
    ],
    "Human Interest / Odd News": [
        ("competitive eating", 3.0), ("eating contest", 2.8), ("world record", 2.8),
        ("book of records", 2.8), ("bizarre", 2.6), ("unusual", 2.2), ("quirky", 2.4),
        ("odd news", 2.8), ("giant", 1.6), ("largest bowl", 2.6), ("longest", 1.6),
        ("eccentric", 2.4), ("human interest", 2.6), ("heartwarming", 2.2),
        ("strange", 2.0), ("record-breaking", 2.2), ("100-year-old", 2.2),
        ("rescued", 1.8), ("cat", 1.2), ("viral", 1.4),
        # Bahasa Melayu
        ("tular", 2.0), ("unik", 2.0), ("pelik", 2.4), ("luar biasa", 2.2),
        ("rekod dunia", 2.8), ("malaysia book of records", 3.0), ("mengharukan", 2.4),
    ],
    "Other": [],
}

FOOD_SIGNAL_WORDS = (
    "food", "dining", "restaurant", "f&b", "eatery", "hawker", "nasi lemak",
    "satay", "laksa", "kuih", "mukbang", "eating", "diet", "nutrition",
    "coffee", "cafe", "bakery", "stall", "menu", "recipe", "culinary",
    "durian", "noodle", "kopitiam", "food prices", "food inflation", "beverage",
)

TAG_RE = re.compile(r"<[^>]+>")

# Pre-compile whole-word regexes for every keyword in CATEGORY_RULES so short words
# (like 'tren', 'ets', 'tol', 'port', 'bas', 'bus', 'dam') NEVER match inside unrelated words
# like 'trend', 'gets', 'told', 'report', 'based', 'business', or 'damaging'!
_COMPILED_CATEGORY_RULES: Dict[str, List[Tuple[re.Pattern, float]]] = {
    cat: [
        (re.compile(rf"\b{re.escape(kw.strip())}\b", re.I), weight)
        for kw, weight in rules
        if kw.strip()
    ]
    for cat, rules in CATEGORY_RULES.items()
}


def has_food_signal(text: str) -> bool:
    low = (text or "").lower()
    return any(w in low for w in FOOD_SIGNAL_WORDS)


_PHOTO_CAPTION_PREFIX_RE = re.compile(
    r"^[^.\n]{0,220}\((?:bernama|file|courtesy|fb|facebook|twitter|x|instagram|supplied|pic|photo)[^)]*\)\s*",
    re.I,
)
_INCIDENTAL_LANDMARK_FOOD_RE = re.compile(
    r"\b(?:near|outside|behind|opposite|in front of|beside|along|at)\s+(?:an?\s+)?(?:kedai kopi|kopitiam|eatery|restaurant|restoran|cafe|warung|gerai|mamak|stall)\b",
    re.I,
)


def classify_categories(
    title: str,
    summary: str,
    source_hint: str = "",
) -> Tuple[str, List[str], float]:
    """
    Classify an article into:
      - 1 primary category (one of the 13 categories)
      - 0 to 2 optional secondary category tags
      - classification_confidence (0.0 - 1.0; < 0.55 flagged for admin review)
    """
    title_low = (title or "").lower()
    # Strip photo caption prefixes like "Customers at a restaurant... (Bernama pic)" before scoring
    body_cleaned = _PHOTO_CAPTION_PREFIX_RE.sub("", summary or "")
    # Mask incidental landmark mentions like "near Kedai Kopi Chui" or "outside an eatery"
    body_for_food = _INCIDENTAL_LANDMARK_FOOD_RE.sub(" near landmark ", body_cleaned).lower()
    body_low = body_cleaned.lower()
    src_low = (source_hint or "").lower()
    is_food_feed = any(tok in src_low for tok in ("eat-drink", "eat/drink", "foodie"))

    scores: Dict[str, float] = {}
    title_hits_by_cat: Dict[str, int] = {}
    body_hits_by_cat: Dict[str, int] = {}
    for cat, rules in _COMPILED_CATEGORY_RULES.items():
        if not rules:
            continue
        score = 0.0
        t_hits = 0
        b_hits = 0
        target_body = body_for_food if cat == "Food & Drink / Dining" else body_low
        for pat, weight in rules:
            if pat.search(title_low):
                score += weight * 2.4  # Headline topic strongly dominates incidental body words
                t_hits += 1
            elif pat.search(target_body):
                score += weight
                b_hits += 1
        if score > 0:
            scores[cat] = score
            title_hits_by_cat[cat] = t_hits
            body_hits_by_cat[cat] = b_hits

    # Guard against a single stray food word in the body hijacking a non-food article
    if (
        "Food & Drink / Dining" in scores
        and not is_food_feed
        and title_hits_by_cat.get("Food & Drink / Dining", 0) == 0
        and body_hits_by_cat.get("Food & Drink / Dining", 0) < 2
    ):
        scores["Food & Drink / Dining"] *= 0.45

    # Gentle source section boost for dedicated lifestyle / eat-drink feeds
    if is_food_feed:
        scores["Food & Drink / Dining"] = scores.get("Food & Drink / Dining", 0.0) + 2.0
    elif "lifestyle" in src_low or "life" in src_low or "leisure" in src_low:
        if has_food_signal(f"{title_low} {body_for_food}"):
            scores["Lifestyle / Culture"] = scores.get("Lifestyle / Culture", 0.0) + 1.4

    if not scores:
        return "Other", [], 0.35

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    primary_cat, top_score = ranked[0]

    # Pick up to 2 optional secondary tags that scored meaningfully
    secondary: List[str] = []
    for cat, sc in ranked[1:]:
        if sc >= 2.2 and sc >= top_score * 0.38:
            secondary.append(cat)
        if len(secondary) >= 2:
            break

    # Compute realistic confidence (low when weak or closely tied with weak signals)
    if top_score >= 6.0:
        confidence = 0.92
    elif top_score >= 4.0:
        confidence = 0.82
    elif top_score >= 2.5:
        confidence = 0.68
    else:
        confidence = 0.44  # Flagged for admin review (< 0.55)

    # Slightly reduce confidence if runner-up is virtually tied at low overall score
    if len(ranked) > 1 and top_score < 4.5 and ranked[1][1] >= top_score * 0.92:
        confidence = min(confidence, 0.50)

    return primary_cat, secondary, round(confidence, 2)


def clean_summary(title: str, raw_desc: str, source_name: str) -> str:
    """Produce a clean 2-3 sentence summary from RSS/API description text (handles double-encoded HTML)."""
    text = html.unescape(html.unescape(raw_desc or ""))
    text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"(The post .*? appeared first on .*?)$", "", text, flags=re.IGNORECASE).strip()

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if len(s.strip()) >= 15]
    if len(sentences) >= 2:
        summary = " ".join(sentences[:3])
    elif len(sentences) == 1:
        summary = f"{sentences[0]} Reported by {source_name} covering local developments in Malaysia."
    else:
        summary = (
            f"{title.rstrip('.')}. "
            f"This report from {source_name} documents local events and developments in Malaysia."
        )
    if len(summary) > 650:
        summary = summary[:647].rstrip() + "..."
    return summary


class LocationMatcher:
    """
    3-tier location matcher:
      1. Exact place / landmark / market / eatery hub -> location_accuracy = 'exact' or 'place'
      2. District name or alias match                 -> location_accuracy = 'district_center'
      3. No detectable Malaysia location              -> None (caller stores as status='needs_location')
    """

    def __init__(self, session: Session):
        districts = session.execute(select(District)).scalars().all()
        self.by_name_state: Dict[Tuple[str, str], District] = {
            (d.name.lower(), d.state.lower()): d for d in districts
        }
        self.districts_sorted: List[District] = sorted(
            districts, key=lambda d: len(d.name), reverse=True
        )
        self._by_ref: Dict[str, District] = {d.boundary_ref: d for d in self.districts_sorted}
        # Snapshot district info as plain dicts so LocationMatcher is safe after session closes
        self._district_info: Dict[int, Dict[str, Any]] = {
            d.id: {
                "id": d.id,
                "name": d.name,
                "state": d.state,
                "latitude": d.latitude,
                "longitude": d.longitude,
                "boundary_ref": d.boundary_ref,
            }
            for d in self.districts_sorted
        }
        self._info_by_ref: Dict[str, Dict[str, Any]] = {
            info["boundary_ref"]: info for info in self._district_info.values()
        }
        self._info_sorted: List[Dict[str, Any]] = [
            self._district_info[d.id] for d in self.districts_sorted
        ]
        # Precompute average centroid per state for state-wide (Negeri) news
        by_st: Dict[str, List[Dict[str, Any]]] = {}
        for info in self._info_sorted:
            by_st.setdefault(info["state"], []).append(info)
        self._state_centers: Dict[str, Tuple[float, float]] = {
            st: (
                round(sum(x["latitude"] for x in items) / len(items), 5),
                round(sum(x["longitude"] for x in items) / len(items), 5),
            )
            for st, items in by_st.items()
        }
        self.place_patterns = []
        for pname, dname, state, lat, lon, acc in sorted(
            MALAYSIA_PLACES, key=lambda p: len(p[0]), reverse=True
        ):
            dist = self.by_name_state.get((dname.lower(), state.lower()))
            if dist:
                pat = re.compile(rf"\b{re.escape(pname)}\b", re.IGNORECASE)
                self.place_patterns.append((pat, pname, self._district_info[dist.id], lat, lon, acc))

        self.district_patterns = []
        # District names that collide with common English words (must require explicit context!)
        ambiguous_districts = {"song", "bau", "sik", "yan", "daro", "matu", "pakan", "pusa"}
        for d in self.districts_sorted:
            if d.name.lower() in ambiguous_districts:
                pat = re.compile(
                    rf"\b(?:in|at|near|of|from)\s+{re.escape(d.name)}\b|\b{re.escape(d.name)}\s+(?:district|town|sarawak|kedah|pekan|daerah)\b",
                    0,  # Case-sensitive capitalized match required!
                )
            else:
                flags = 0 if len(d.name) <= 3 else re.IGNORECASE
                pat = re.compile(rf"\b{re.escape(d.name)}\b", flags)
            self.district_patterns.append((pat, self._district_info[d.id]))

        self.alias_patterns = []
        for alias, (dname, state) in sorted(
            DISTRICT_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True
        ):
            dist = self.by_name_state.get((dname.lower(), state.lower()))
            if dist:
                flags = 0 if len(alias) <= 2 else re.IGNORECASE
                target = alias.upper() if len(alias) <= 2 else alias
                pat = re.compile(rf"\b{re.escape(target)}\b", flags)
                self.alias_patterns.append((pat, self._district_info[dist.id]))

    def match(self, title: str, summary: str) -> Optional[Dict[str, object]]:
        combined = f"{title} {summary}"

        for pat, pname, dist, lat, lon, acc in self.place_patterns:
            if pat.search(combined):
                return {
                    "district_id": dist["id"],
                    "district_name": dist["name"],
                    "state": dist["state"],
                    "place_name": f"{pname}, {dist['state']}",
                    "latitude": lat,
                    "longitude": lon,
                    "location_accuracy": acc,
                }

        for pat, dist in self.district_patterns:
            if pat.search(combined):
                return {
                    "district_id": dist["id"],
                    "district_name": dist["name"],
                    "state": dist["state"],
                    "place_name": f"{dist['name']}, {dist['state']}",
                    "latitude": dist["latitude"],
                    "longitude": dist["longitude"],
                    "location_accuracy": "district_center",
                }

        for pat, dist in self.alias_patterns:
            if pat.search(combined):
                return {
                    "district_id": dist["id"],
                    "district_name": dist["name"],
                    "state": dist["state"],
                    "place_name": f"{dist['name']}, {dist['state']}",
                    "latitude": dist["latitude"],
                    "longitude": dist["longitude"],
                    "location_accuracy": "district_center",
                }

        # Tier 3: No fast local district/place match
        return None

    def match_state_wide(self, title: str, summary: str) -> Optional[Dict[str, object]]:
        """Match a state-wide (Negeri) mention when no specific district/town is named.
        Returns district_id=None and location_accuracy='state_wide' so district != state."""
        cleaned_sum = _strip_boilerplate(summary or "")
        # Prefer headline state mentions first, then summary
        for text_chunk in (title or "", cleaned_sum):
            for st_name, pat in STATE_WIDE_PATTERNS:
                if pat.search(text_chunk):
                    lat, lon = self._state_centers.get(st_name, (3.139, 101.6869))
                    return {
                        "scope": "state",
                        "district_id": None,
                        "district_name": f"{st_name} (State-wide)",
                        "state": st_name,
                        "place_name": f"{st_name} (State-wide)",
                        "latitude": lat,
                        "longitude": lon,
                        "location_accuracy": "state_wide",
                    }
        return None

    def resolve_by_boundary_ref(self, boundary_ref: str) -> Optional[Dict[str, Any]]:
        return self._info_by_ref.get(boundary_ref)

    def _has_known_malaysia_place(self, text: str) -> bool:
        if not text:
            return False
        for pat, *_ in self.place_patterns:
            if pat.search(text):
                return True
        for pat, _ in self.district_patterns:
            if pat.search(text):
                return True
        for pat, _ in self.alias_patterns:
            if pat.search(text):
                return True
        return False

    def smart_match(
        self,
        title: str,
        summary: str,
        *,
        article_url: Optional[str] = None,
        source_name: str = "",
        allow_web_read: bool = True,
        allow_geocode: bool = True,
    ) -> Dict[str, Any]:
        """
        Strict Malaysia-only 5-stage automatic location detector:
          0. Malaysia-only relevance gate FIRST (rejects global/foreign/non-MY stories
             even if a local outlet prepends a 'PETALING JAYA:' or 'KUALA LUMPUR:' dateline!).
          1. Fast local gazetteer + 160 DOSM districts + aliases on title + summary.
          2. Dynamic Malaysian place-name extraction (datelines, Kampung/Sungai/Jalan/Taman,
             'in/at/near <Place>') + live cached OpenStreetMap Nominatim geocoding +
             exact DOSM Point-in-Polygon district matching.
          3. If still unlocated and a real URL exists, fetch & read the full article
             webpage body, re-verify strict Malaysia-only relevance, and repeat stages 1 & 2.
        """
        # Stage 0a: STRICT No-Politics & No-Crime gate BEFORE any location matching!
        is_pol, pol_reason = is_political_news(title, summary)
        if is_pol:
            return {
                "location": None,
                "is_foreign": True,
                "is_political": True,
                "is_malaysia": False,
                "foreign_reason": pol_reason or "Politics news excluded",
                "extracted_summary": None,
                "method": "politics_filtered",
            }
        is_cr, cr_reason = is_crime_news(title, summary)
        if is_cr:
            return {
                "location": None,
                "is_foreign": True,
                "is_crime": True,
                "is_malaysia": False,
                "foreign_reason": cr_reason or "Crime news excluded",
                "extracted_summary": None,
                "method": "crime_filtered",
            }

        # Stage 0b: STRICT Malaysia-only gate BEFORE any location matching!
        is_my, reason = check_malaysia_relevance(
            title,
            summary,
            source_name=source_name,
            has_known_place_fn=self._has_known_malaysia_place,
        )
        if not is_my:
            # If summary is just a GDELT title-echo placeholder and headline is neutral
            # (not explicitly foreign), allow Stage 3 webpage read before deciding!
            is_placeholder = "covering local developments in Malaysia." in (summary or "") or (
                (summary or "").strip().lower().startswith((title or "").strip().lower()[:40])
            )
            explicitly_foreign = bool(reason and reason.startswith(("Foreign ", "Global ")))
            if explicitly_foreign or not (allow_web_read and is_placeholder and article_url):
                return {
                    "location": None,
                    "is_foreign": True,
                    "is_malaysia": False,
                    "foreign_reason": reason or "Non-Malaysian / global news",
                    "extracted_summary": None,
                    "method": "foreign_filtered",
                }

        # Stage 1: Fast local match on headline + summary (only if Malaysia-relevant)
        if is_my:
            loc = self.match(title, summary)
            if loc:
                return {
                    "location": loc,
                    "is_foreign": False,
                    "is_malaysia": True,
                    "foreign_reason": None,
                    "extracted_summary": None,
                    "method": "local_gazetteer",
                }

        state_hint = _infer_state_hint_from_source_or_text(source_name, f"{title} {summary}")

        # Stage 2: Dynamic place-name extraction + Nominatim Malaysia geocoding + DOSM Point-in-Polygon
        if is_my and allow_geocode:
            geo_loc = self._extract_and_geocode(title, summary, state_hint=state_hint)
            if geo_loc:
                return {
                    "location": geo_loc,
                    "is_foreign": False,
                    "is_malaysia": True,
                    "foreign_reason": None,
                    "extracted_summary": None,
                    "method": "nominatim_pip",
                }

        # Stage 2.5: If no specific district found yet, check if article is clearly State-wide (Negeri)
        # (Wait until after Stage 3 webpage read if URL is readable so we don't miss a specific district in body!)
        if not allow_web_read or not article_url:
            st_loc = self.match_state_wide(title, summary)
            if st_loc:
                return {
                    "location": st_loc,
                    "is_foreign": False,
                    "is_malaysia": True,
                    "foreign_reason": None,
                    "extracted_summary": None,
                    "method": "state_wide_match",
                }

        # Stage 3: Fetch and read the actual news webpage body (great for GDELT & short RSS excerpts!)
        extracted_summary: Optional[str] = None
        if allow_web_read and article_url and article_url.startswith(("http://", "https://")):
            body_text = fetch_article_lead_text(article_url, timeout=4)
            if body_text:
                is_pol_body, pol_reason_body = is_political_news(title, summary, body=body_text)
                if is_pol_body:
                    return {
                        "location": None,
                        "is_foreign": True,
                        "is_political": True,
                        "is_malaysia": False,
                        "foreign_reason": pol_reason_body or "Politics news excluded",
                        "extracted_summary": None,
                        "method": "politics_filtered_body",
                    }
                is_cr_body, cr_reason_body = is_crime_news(title, summary, body=body_text)
                if is_cr_body:
                    return {
                        "location": None,
                        "is_foreign": True,
                        "is_crime": True,
                        "is_malaysia": False,
                        "foreign_reason": cr_reason_body or "Crime news excluded",
                        "extracted_summary": None,
                        "method": "crime_filtered_body",
                    }
                is_my_body, reason_body = check_malaysia_relevance(
                    title,
                    summary,
                    body=body_text,
                    source_name=source_name,
                    has_known_place_fn=self._has_known_malaysia_place,
                )
                if not is_my_body:
                    return {
                        "location": None,
                        "is_foreign": True,
                        "is_malaysia": False,
                        "foreign_reason": reason_body or "Non-Malaysian / global news",
                        "extracted_summary": None,
                        "method": "foreign_filtered_body",
                    }
                is_my = True

                # Improve placeholder summary (e.g. GDELT) with real sentences from the article
                if (
                    "covering local developments in Malaysia." in (summary or "")
                    or "documents local events and developments in Malaysia." in (summary or "")
                ):
                    extracted_summary = clean_summary(title, body_text, source_name or "News Source")

                # Re-run fast local matcher on full article body!
                loc_body = self.match(title, body_text)
                if loc_body:
                    return {
                        "location": loc_body,
                        "is_foreign": False,
                        "is_malaysia": True,
                        "foreign_reason": None,
                        "extracted_summary": extracted_summary,
                        "method": "article_body_local",
                    }

                # Re-run dynamic extraction + Nominatim geocoding on full article body!
                if allow_geocode:
                    body_state_hint = _infer_state_hint_from_source_or_text(source_name, f"{title} {body_text[:800]}")
                    geo_body = self._extract_and_geocode(title, body_text[:1500], state_hint=body_state_hint)
                    if geo_body:
                        return {
                            "location": geo_body,
                            "is_foreign": False,
                            "is_malaysia": True,
                            "foreign_reason": None,
                            "extracted_summary": extracted_summary,
                            "method": "article_body_nominatim_pip",
                        }

        if not is_my:
            return {
                "location": None,
                "is_foreign": True,
                "is_malaysia": False,
                "foreign_reason": reason or "No Malaysian context detected",
                "extracted_summary": None,
                "method": "non_malaysia_filtered",
            }

        # Stage 4: State-wide (Negeri) fallback after checking full article body for any specific district
        st_loc_final = self.match_state_wide(title, extracted_summary or summary)
        if st_loc_final:
            return {
                "location": st_loc_final,
                "is_foreign": False,
                "is_malaysia": True,
                "foreign_reason": None,
                "extracted_summary": extracted_summary,
                "method": "state_wide_match",
            }

        return {
            "location": None,
            "is_foreign": False,
            "is_malaysia": True,
            "foreign_reason": None,
            "extracted_summary": extracted_summary,
            "method": "unresolved",
        }

    def resolve_district_by_point(self, lat: float, lon: float) -> Optional[Dict[str, Any]]:
        ref = DistrictPolygonIndex.get().find_boundary_ref(lat, lon)
        if ref:
            dist = self.resolve_by_boundary_ref(ref)
            if dist:
                return dist
        best: Optional[Dict[str, Any]] = None
        best_d2 = 0.35 * 0.35
        for d in self._info_sorted:
            d2 = (d["latitude"] - lat) ** 2 + (d["longitude"] - lon) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best = d
        return best

    def _extract_and_geocode(
        self, title: str, text: str, *, state_hint: Optional[str] = None
    ) -> Optional[Dict[str, object]]:
        candidates = extract_candidate_places(title, text)
        for cand in candidates[:2]:
            hit = geocode_malaysia_place(cand, state_hint=state_hint, allow_network=True)
            if hit:
                dist = self.resolve_district_by_point(hit["latitude"], hit["longitude"])
                if dist:
                    return {
                        "district_id": dist["id"],
                        "district_name": dist["name"],
                        "state": dist["state"],
                        "place_name": f"{hit['place_name']}, {dist['state']}",
                        "latitude": hit["latitude"],
                        "longitude": hit["longitude"],
                        "location_accuracy": hit.get("location_accuracy", "place"),
                    }
        return None


# ----------------------------------------------------------------------------
# Dynamic Malaysian Toponym Extraction & Foreign Wire News Detection
# ----------------------------------------------------------------------------
_NON_PLACE_WORDS = {
    "the", "a", "an", "this", "that", "these", "those", "its", "their", "our", "his", "her",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november", "december",
    "malaysia", "malaysian", "government", "ministry", "police", "court", "state", "federal", "national",
    "one", "two", "three", "four", "five", "new", "old", "big", "small", "first", "second", "third",
    "apec", "asean", "un", "who", "report", "news", "photo", "xinhua", "bernama", "reuters", "afp",
    "modern", "beauty", "homes", "exterior", "design", "style", "business", "market", "world", "global",
    "asia", "pacific", "europe", "america", "africa", "online", "digital", "social", "media",
    "ringgit", "million", "billion", "percent", "budget", "finance", "economy", "education",
    "president", "minister", "prime", "chief", "director", "chairman", "officer", "spokesman",
    "year", "years", "month", "week", "today", "yesterday", "tomorrow", "annual", "recent",
    "sabah", "sarawak", "selangor", "johor", "perak", "kedah", "kelantan", "terengganu",
    "pahang", "penang", "melaka", "perlis", "negeri sembilan",
    # Major foreign cities/countries/landmarks that must NEVER be geocoded as Malaysian cafes/roads
    "bali", "jakarta", "bandung", "java", "indonesia", "indonesian", "singapore", "bangkok",
    "thailand", "manila", "philippines", "hanoi", "vietnam", "tokyo", "osaka", "japan", "seoul",
    "korea", "beijing", "shanghai", "shenzhen", "guangdong", "china", "hong kong", "taipei",
    "taiwan", "india", "delhi", "mumbai", "solan", "dhaka", "bangladesh", "london", "paris",
    "rome", "madrid", "berlin", "athens", "acropolis", "moscow", "kyiv", "dubai", "riyadh",
    "doha", "cairo", "gaza", "jerusalem", "tehran", "hollywood", "dallas", "new york",
    "washington", "california", "texas", "chicago", "los angeles", "sydney", "melbourne",
    "australia", "canada", "toronto", "vatican", "europe", "britain", "england", "france",
    "germany", "italy", "spain", "ecuador", "brazil", "mexico",
}

# Newspaper dateline: "BINGKOR:", "SOOK:", "LAHAD DATU (Nov 23):", "KOTA KINABALU, Nov 25 —", "LONDON, Nov 24 —"
_DATELINE_RE = re.compile(
    r"^\s*([A-Z][A-Z\s'\-]{2,26})(?:\s*\([^)]{2,18}\)|,\s*[A-Z][a-z]{2,9}\s+\d{1,2}(?:,\s*\d{4})?)?\s*(?::|—|–|--|\s-\s)"
)

# Malaysian geographic prefix patterns (Kampung/Kg, Sungai/Sg, Jalan/Jln, Taman, Felda, Pulau, Bukit, etc.)
_MY_PREFIX_RE = re.compile(
    r"\b((?:Kampung|Kg\.?|Sungai|Sg\.?|Jalan|Jln\.?|Taman|Bandar|Pekan|Felda|Mukim|Pulau|Bukit|Teluk|Tanjung|Tg\.?|Kuala|Lembah|Pasar|Hospital|Universiti|Ladang|Batu|Simpang|Pantai|LRT|MRT)\s+[A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){0,2})\b"
)

# Sub-district / village / town suffix patterns: "Sook village", "Dalit Sub-district"
_MY_SUFFIX_RE = re.compile(
    r"\b([A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+)?)\s+(?:Sub-district|sub-district|village|town|district|mukim|area|jetty|market|waterfall|beach|island)\b"
)

# Prepositional capitalized place names: "in Bingkor", "at Merampong", "near Kundasang"
_PREP_PLACE_RE = re.compile(
    r"\b(?:in|at|near|off|around)\s+([A-Z][a-z'\-]+(?:\s+[A-Z][a-z'\-]+){0,2})\b"
)

_FOREIGN_DATELINES = {
    "shenzhen", "beijing", "shanghai", "guangzhou", "hong kong", "taipei", "macau",
    "washington", "new york", "los angeles", "hollywood", "chicago", "dallas", "san francisco",
    "miami", "seattle", "boston", "houston", "atlanta", "las vegas", "silicon valley",
    "london", "paris", "madrid", "berlin", "rome", "vatican", "vatican city", "brussels",
    "geneva", "zurich", "amsterdam", "stockholm", "oslo", "copenhagen", "vienna", "lisbon",
    "athens", "warsaw", "prague", "dublin", "moscow", "kyiv", "kiev", "istanbul", "ankara",
    "tokyo", "osaka", "seoul", "pyongyang", "manila", "bangkok", "jakarta", "bali", "bandung",
    "hanoi", "ho chi minh city", "phnom penh", "vientiane", "yangon", "naypyidaw",
    "singapore", "bandar seri begawan", "dhaka", "new delhi", "delhi", "mumbai", "kolkata",
    "bengaluru", "chennai", "islamabad", "karachi", "colombo", "kathmandu", "kabul",
    "sydney", "melbourne", "canberra", "brisbane", "perth", "auckland", "wellington",
    "riyadh", "jeddah", "dubai", "abu dhabi", "doha", "kuwait city", "muscat", "manama",
    "tehran", "baghdad", "damascus", "beirut", "amman", "jerusalem", "tel aviv", "gaza",
    "cairo", "nairobi", "johannesburg", "cape town", "lagos", "addis ababa", "rabat",
    "havana", "mexico city", "bogota", "lima", "quito", "caracas", "santiago",
    "buenos aires", "sao paulo", "rio de janeiro", "brasilia", "ottawa", "toronto", "montreal",
}

# Bureau datelines Malaysian newsrooms sometimes prepend even to syndicated global/fluff pieces
_MY_BUREAU_DATELINES = {
    "petaling jaya", "kuala lumpur", "shah alam", "george town", "subang jaya", "putrajaya",
}

# Global / international conflict, celebrity, or foreign-only topics that MUST NEVER enter this Malaysia-only map
# (Split into ALWAYS-BLOCK global conflicts/foreign celebs vs BLOCK-UNLESS-MALAYSIA-IN-HEADLINE)
_ALWAYS_GLOBAL_BLOCK_RE = re.compile(
    r"\b("
    r"joe biden|kamala harris|white house|pentagon|capitol hill|"
    r"jensen huang|nvidia|jennifer lopez|ben affleck|taylor swift|ariana grande|gordon ramsay|"
    r"beyonce|kardashian|hollywood|oscars|grammys|country music awards|"
    r"gaza|israeli|israel|hamas|hezbollah|houthi|west bank|rafah|idf|netanyahu|"
    r"ukraine|ukrainian|zelensky|kremlin|putin|nato|"
    r"un warns|un chief|un security council|world health organization|who warns|"
    r"ariane\s*6|shenzhou|spanish vote|greensteel australia|"
    r"cristiano ronaldo|lionel messi|al[- ]nassr|al[- ]sadd|premier league|la liga|nba|nfl|mlb|"
    r"van gogh|pope francis|vatican|acropolis|jfk|fiona the hippo|booker prize|"
    r"chula experts|sial shanghai|golden dragon exercise|bengal minister|china-japan|"
    r"asian stocks retreat|oddities of the natural world|why postcards still feel special|beauty of modern homes"
    r")\b",
    re.I,
)

# Global topics blocked UNLESS the headline explicitly mentions Malaysia / a Malaysian entity
_CONDITIONAL_GLOBAL_BLOCK_RE = re.compile(
    r"\b("
    r"donald trump|trump|wall street|nasdaq|dow jones|goldman sachs|jpmorgan|elon musk|"
    r"shein|huawei|bytedance|openai|meta platforms|xinhua|"
    r"united nations|apec|grand theft auto|gta\s*vi|gta\s*6"
    r")\b",
    re.I,
)

# Foreign countries / major non-Malaysian cities
_FOREIGN_SIGNALS = [
    ("China / East Asia", re.compile(r"\b(china|chinese|shenzhen|guangdong|beijing|shanghai|hong kong|taiwan|taipei|japan|japanese|tokyo|osaka|south korea|north korea|seoul|pyongyang)\b", re.I)),
    ("United States / Americas", re.compile(r"\b(united states|u\.s\.|us military|us access|us conviction|us pauses|us consumer|us data center|washington|new york|california|texas|florida|chicago|los angeles|dallas|silicon valley|canada|canadian|toronto|ottawa|cuba|cuban|havana|ecuador|brazil|mexico|argentina|colombia|venezuela|chile|peru)\b", re.I)),
    ("Europe / Russia", re.compile(r"\b(europe|european union|spain|spanish|madrid|france|french|paris|germany|german|berlin|britain|british|england|london|scotland|italy|italian|rome|brussels|switzerland|geneva|netherlands|sweden|norway|poland|greece|athens|russia|russian|moscow|ukraine|kyiv)\b", re.I)),
    ("Middle East / Africa", re.compile(r"\b(riyadh|saudi arabia|saudi|uae|dubai|abu dhabi|qatar|doha|iran|iranian|tehran|iraq|syria|lebanon|yemen|egypt|cairo|turkey|ankara|istanbul|africa|south africa|nigeria|kenya|sudan)\b", re.I)),
    ("Asia-Pacific (non-MY)", re.compile(r"\b(philippines|philippine|manila|indonesia|indonesian|jakarta|bali|bandung|java|sumatra|thailand|thai|bangkok|phuket|vietnam|vietnamese|hanoi|ho chi minh|cambodia|cambodian|phnom penh|laos|myanmar|india|indian\s+(?:govt|government|pm|minister|economy|court|police|state|army)|new delhi|mumbai|kolkata|bangladesh|bangladeshi|dhaka|bengal|pakistan|sri lanka|australia|australian|sydney|melbourne|canberra|new zealand|auckland)\b", re.I)),
    ("Singapore (non-cross-border)", re.compile(r"\b(singapore|singaporean)\b", re.I)),
]

# Strong positive Malaysian relevance signals (states, federal territories, institutions, currency, cultural/geo terms)
_MY_STRONG_CONTEXT_RE = re.compile(
    r"\b("
    r"malaysia|malaysian|malaysians|m['’]sia|peninsular|semenanjung|borneo|"
    r"sabah|sabahan|sabahans|sarawak|sarawakian|s['’]wak|selangor|selangorian|johor|johorean|"
    r"perak|perakian|penang|pulau pinang|penangite|kedah|kedahan|kelantan|kelantanese|"
    r"terengganu|t['’]gganu|pahang|melaka|malacca|negeri sembilan|n\.?\s*sembilan|perlis|"
    r"kuala lumpur|putrajaya|labuan|klang valley|petaling jaya|shah alam|subang jaya|rexkl|"
    r"george town|butterworth|ipoh|taiping|alor setar|sungai petani|langkawi|kangar|kulim|"
    r"seremban|port dickson|kuantan|bentong|genting|cameron highlands|kuala terengganu|"
    r"kota bharu|johor bahru|iskandar puteri|pasir gudang|batu pahat|muar|kluang|segamat|"
    r"kota kinabalu|sandakan|tawau|lahad datu|keningau|semporna|ranau|kundasang|tuaran|papar|penampang|kudat|bingkor|sook|"
    r"kuching|miri|sibu|bintulu|samarahan|kapit|limbang|sarikei|sri aman|mukah|betong|lawas|jemoreng|"
    r"ringgit|rm\s?\d[\d,\.]*|"
    r"dewan rakyat|dewan negara|parliament|bukit aman|pdrm|sprm|macc|bomba|jpj|dbkl|mbpj|mbsa|mbpp|mbjb|"
    r"bursa malaysia|bursa|klci|fbm klci|bank negara|bnm|petronas|tnb|tenaga nasional|maybank|cimb|rhb|ambank|public bank|hong leong|"
    r"airasia|malaysia airlines|mas\b|mag\b|ioi\b|sime darby|axiata|celcomdigi|maxis|gamuda|sunway|sp setia|khazanah|proton|perodua|"
    r"kwsp|epf|socso|perkeso|lhdn|ptptn|felda|mara|jakim|jawi|kkm|kpm|mcmc|skmm|eaic|kpwkm|bernama|"
    r"anwar ibrahim|anwar|zahid hamidi|zahid|rafizi|anthony loke|hannah yeoh|abang johari|hajiji|sanusi|chow kon yeow|amirudin|onn hafiz|"
    r"menteri besar|chief minister|adun|dun\b|umno|pkr|dap\b|bersatu|perikatan nasional|pakatan harapan|barisan nasional|gps\b|grs\b|warisan|mca\b|mic\b|"
    r"sultan of|yang di-pertuan agong|agong|datuk seri|datuk|tan sri|tun\s+[A-Za-z]+|"
    r"spm\b|stpm\b|mrsm|uitm|ukm\b|usm\b|upm\b|utm\b|ums\b|unimas|utar|iium|uiam|universiti malaya|"
    r"kampung|kg\.?\s+[A-Za-z]+|sungai|sg\.?\s+[A-Za-z]+|jalan|jln\.?\s+[A-Za-z]+|taman\s+[A-Za-z]+|bandar\s+[A-Za-z]+|pekan\s+[A-Za-z]+|mukim|daerah|pulau\s+[A-Za-z]+|bukit\s+[A-Za-z]+|teluk\s+[A-Za-z]+|tanjung\s+[A-Za-z]+|lembah\s+[A-Za-z]+|"
    r"lrt\b|mrt\b|ktm\b|ktmb|ets\b|rts link|causeway|second link|plus highway|pan borneo|ecrl|"
    r"nasi lemak|char kuey teow|roti canai|satay|rendang|laksa|kopitiam|mamak|kuih|cendol|teh tarik|musang king|durian|harimau malaya|sukma|"
    r"bumiputera|orang asli|iban|kadazan|dusun|dayak|bajau|peranakan|hari raya|aidilfitri|kaamatan|gawai|merdeka|ramadan bazaar|"
    r"kerajaan negeri|kerajaan persekutuan|majlis perbandaran|majlis bandaraya|dewan bandaraya|balai polis|mahkamah majistret|mahkamah sesyen|ketua polis|jabatan bomba|jpbm|kementerian kesihatan|kementerian pendidikan|motac|pelancongan malaysia|penduduk tempatan|mangsa banjir|pusat pemindahan sementara"
    r")\b",
    re.I,
)

# Culinary/cultural nationality adjectives allowed in headlines when paired with Malaysian context
_CULINARY_ADJ_RE = re.compile(r"\b(british|chinese|italian|japanese|korean|french|thai|indian|vietnamese|indonesian)\b", re.I)

_BOILERPLATE_RE = re.compile(
    r"(?:Reported by [^.]*covering local developments in Malaysia\.|This report from [^.]*documents local events and developments in Malaysia\.)",
    re.I,
)


def _strip_boilerplate(text: str) -> str:
    return _BOILERPLATE_RE.sub("", text or "").strip()


def _strip_leading_dateline(text: str) -> Tuple[Optional[str], str]:
    """Return (dateline_lower_or_None, remaining_text)."""
    raw = (text or "").strip()
    m = _DATELINE_RE.match(raw)
    if not m:
        return None, raw
    dl = re.sub(r"\s+", " ", m.group(1)).strip().lower()
    rest = raw[m.end():].strip()
    return dl, rest


def _mentions_malaysia(text: str, has_known_place_fn=None) -> bool:
    cleaned = _strip_boilerplate(text)
    if _MY_STRONG_CONTEXT_RE.search(cleaned):
        return True
    if has_known_place_fn and has_known_place_fn(cleaned):
        return True
    return False


def check_malaysia_relevance(
    title: str,
    summary: str,
    *,
    body: str = "",
    source_name: str = "",
    has_known_place_fn=None,
) -> Tuple[bool, Optional[str]]:
    """
    Strict Malaysia-only gate. Returns (is_malaysia, reject_reason).
    Rejects:
      1. Foreign-city datelines (SHENZHEN:, LONDON, Nov 24 —, BANDUNG, Nov 21 —, HAVANA:, RIYADH:, etc.).
      2. Always-blocked global conflicts, foreign politicians/celebrities, and global fluff
         (Trump, Nvidia, Jennifer Lopez, Gaza/Israel, Ukraine/Russia, UN/WHO, Booker Prize, etc.).
      3. Conditional global topics (Wall Street, APEC, GTA, Huawei, Shein, Xinhua) unless Malaysia is in headline.
      4. Headlines mentioning a foreign country/city with NO Malaysian place/context in the headline
         (allowing local Malaysian food/culture articles e.g. 'Italian chef' in KL or 'British chippy at REXKL').
      5. Generic non-Malaysian lifestyle/world articles with zero Malaysian relevance in the content
         (ignoring Malaysian newsroom bureau datelines like 'PETALING JAYA:' or 'KUALA LUMPUR:').
    """
    title_clean = (title or "").strip()
    summary_clean = _strip_boilerplate(summary or "")
    body_clean = _strip_boilerplate(body or "")

    dl_sum, sum_no_dl = _strip_leading_dateline(summary_clean)
    dl_body, body_no_dl = _strip_leading_dateline(body_clean)
    dateline = dl_sum or dl_body

    # Combine content WITHOUT Malaysian bureau dateline prefixes ('PETALING JAYA:', 'KUALA LUMPUR:')
    # so syndicated global articles carrying a local newsroom dateline cannot sneak through!
    sum_for_check = sum_no_dl if (dl_sum in _MY_BUREAU_DATELINES) else summary_clean
    body_for_check = body_no_dl if (dl_body in _MY_BUREAU_DATELINES) else body_clean
    content_without_bureau = f"{title_clean} {sum_for_check} {body_for_check[:1200]}".strip()

    # 1. Explicit foreign city dateline (e.g. "SHENZHEN (Nov 25):", "LONDON, Nov 24 —", "BANDUNG, Nov 21 —")
    if dateline and dateline in _FOREIGN_DATELINES:
        return False, f"Foreign dateline ({dateline.title()})"

    # 2. Always-blocked global/foreign topics, conflicts, and celebrities
    lead_text = f"{title_clean} {sum_for_check[:400]}"
    m_always = _ALWAYS_GLOBAL_BLOCK_RE.search(lead_text)
    if m_always:
        return False, f"Global / non-Malaysian topic ({m_always.group(0)})"

    title_has_my = _mentions_malaysia(title_clean, has_known_place_fn)

    # 3. Conditional global topics (blocked unless headline explicitly names Malaysia / a Malaysian entity)
    m_cond = _CONDITIONAL_GLOBAL_BLOCK_RE.search(lead_text)
    if m_cond and not title_has_my:
        return False, f"Global / non-Malaysian topic ({m_cond.group(0)})"

    # 4. Foreign country/city mentioned in the HEADLINE
    for region, pat in _FOREIGN_SIGNALS:
        m_title = pat.search(title_clean)
        if m_title and not title_has_my:
            # Allow genuine Malaysian articles whose summary explicitly has Malaysian agency/officials/places
            # AND where the headline hit is a culinary/cultural adjective or cross-border Malaysian govt topic
            is_culinary_or_border = bool(
                _CULINARY_ADJ_RE.fullmatch(m_title.group(0))
                or re.search(r"\b(border|bernama|deputy prime minister|menteri besar|chief minister|kuala lumpur|petaling jaya|penang|sabah|sarawak)\b", sum_for_check, re.I)
            )
            if not (is_culinary_or_border and _mentions_malaysia(sum_for_check, has_known_place_fn)):
                return False, f"Foreign headline ({region}: {m_title.group(0)})"

    # 5. Require positive Malaysian relevance in the actual content (ignoring bureau datelines)
    content_has_my = _mentions_malaysia(content_without_bureau, has_known_place_fn)
    if not content_has_my:
        for region, pat in _FOREIGN_SIGNALS:
            m_f = pat.search(content_without_bureau)
            if m_f:
                return False, f"Foreign news ({region}: {m_f.group(0)})"
        return False, "No Malaysian context detected (Malaysia-only policy)"

    # 6. Reject foreign wire credit (Xinhua / AFP / Reuters) + foreign country without Malaysia in headline
    if not title_has_my and re.search(r"\b(xinhua|afp|reuters|associated press)\b", content_without_bureau, re.I):
        for region, pat in _FOREIGN_SIGNALS:
            if pat.search(lead_text):
                return False, f"Foreign wire story ({region})"

    return True, None


# Strict Bilingual (EN + Bahasa Melayu) Politics Exclusion Filter
_POLITICS_HEADLINE_RE = re.compile(
    r"\b("
    r"politics|political|politician|politicians|politik|ahli politik|"
    r"parliament|parliamentary|parlimen|dewan rakyat|dewan negara|dewan undangan|dun\b|adun\b|mp\b|mps\b|ahli parlimen|senator|"
    r"election|elections|by-election|polls|pilihan raya|pru\d*|prn\d*|prk\d*|constituency|kerusi parlimen|kerusi dun|manifesto|ballot|voters|pengundi|"
    r"umno|pkr\b|dap\b|pas\b|bersatu|amanah|muda\b|mca\b|mic\b|warisan|gps\b|grs\b|star\b\s+sabah|upko|pbs\b|pbb\b|supp\b|prs\b|pdp\b|"
    r"pakatan harapan|perikatan nasional|barisan nasional|ph-bn|bn-ph|pn\b|coalition|gabungan parti|pembangkang|opposition|parti politik|party polls|party elections|"
    r"cabinet|kabinet|minister|menteri|prime minister|perdana menteri|deputy prime minister|timbalan perdana menteri|pm\b|pmx\b|dpm\b|"
    r"menteri besar|mb\b|chief minister|ketua menteri|cm\b|premier\b|exco\b|speaker\b|motion of confidence|no-confidence|"
    r"anwar ibrahim|anwar\b|zahid hamidi|zahid\b|muhyiddin|hadi awang|mahathir|najib razak|najib\b|rafizi|anthony loke|hannah yeoh|hajiji|sanusi|abang johari|abg johari|abang jo|chow kon yeow|amirudin|onn hafiz|bung moktar|shafie apdal|khairy|syed saddiq|azmin|lim guan eng|mat sabu|tok mat|tony pua|"
    r"independent candidate|calon bebas|federal government|state government|kerajaan negeri|kerajaan persekutuan|kerajaan madani|madani government|putrajaya told|putrajaya urged|wisma putra"
    r")\b",
    re.I,
)

_POLITICS_BODY_WEIGHTS: List[Tuple[str, float]] = [
    ("parliament", 2.2), ("parlimen", 2.2), ("dewan rakyat", 2.5), ("dewan negara", 2.5),
    ("dewan undangan", 2.5), ("adun", 2.4), ("election", 2.4), ("pilihan raya", 2.6),
    ("by-election", 2.8), ("polls", 2.0), ("pru", 2.4), ("prn", 2.4), ("prk", 2.4),
    ("umno", 2.6), ("pakatan harapan", 2.6), ("perikatan nasional", 2.6), ("barisan nasional", 2.6),
    ("pkr", 2.2), ("dap", 2.0), ("bersatu", 2.4), ("warisan", 2.0), ("gps", 2.0), ("grs", 2.0),
    ("coalition", 2.2), ("opposition", 2.2), ("pembangkang", 2.4), ("politik", 2.4),
    ("political", 2.2), ("politician", 2.4), ("cabinet", 2.0), ("kabinet", 2.0),
    ("constituency", 2.2), ("manifesto", 2.4), ("parti", 1.8), ("menteri besar", 2.0),
    ("chief minister", 1.8), ("ketua menteri", 2.0), ("perdana menteri", 2.0), ("prime minister", 2.0),
    ("anwar ibrahim", 2.0), ("zahid hamidi", 2.0), ("muhyiddin", 2.2), ("hadi awang", 2.2),
    ("independent candidate", 4.5), ("calon bebas", 4.5),
]


def is_political_news(title: str, summary: str, *, body: str = "") -> Tuple[bool, Optional[str]]:
    """Return (True, reason) if the article is political news (excluded from this map)."""
    title_clean = (title or "").strip()
    m_title = _POLITICS_HEADLINE_RE.search(title_clean)
    if m_title:
        return True, f"Political news excluded ({m_title.group(0)})"

    text_low = f"{summary or ''} {(body or '')[:1000]}".lower()
    score = 0.0
    hits = []
    for kw, w in _POLITICS_BODY_WEIGHTS:
        if re.search(rf"\b{re.escape(kw)}\b", text_low):
            score += w
            hits.append(kw)
            if score >= 4.2:
                return True, f"Political news excluded ({', '.join(hits[:2])})"
    return False, None


# Strict Bilingual (EN + Bahasa Melayu) Crime, Police & Criminal Court Exclusion Filter
_CRIME_HEADLINE_RE = re.compile(
    r"\b("
    r"crime|crimes|criminal|murder|murdered|killing|killed|homicide|manslaughter|stabbed|stabbing|shot dead|shooting|hacked to death|hacked|parang|machete|slash|slashed|turf war|"
    r"robbery|robbed|robber|burglary|theft|stolen|steal|snatch theft|pickpocket|extortion|forgery|forged|counterfeit|"
    r"police|cops|arrested|arrest|arrests|nabbed|detained|remanded|remand|handcuffed|suspect|suspects|wanted man|probe|riot|"
    r"scam|scammed|scammer|scammers|fraud|fraudulent|cheating|embezzlement|money laundering|cbt\b|online gambling|gambling|cyberbullying|"
    r"smuggling|smuggled|smuggler|contraband|drug|drugs|narcotics|syabu|methamphetamine|heroin|cannabis|ganja|ketum|trafficking|syndicate|seized|seizure|"
    r"bribery|bribe|corruption|corrupt|graft|macc\b|sprm\b|"
    r"rape|raped|molest|molested|sexual assault|child sexual abuse|domestic violence|outrage of modesty|incest|kidnap|kidnapped|abducted|assault|assaulted|beaten|fatal assault|"
    r"charge|charged|charges|acquitted|pleads guilty|pleads not guilty|jail|jailed|prison|imprisonment|whipping|caning|sentenced|convicted|fined|fine\b|lawsuit|sued|"
    r"magistrate|sessions court|high court|federal court|court of appeal|penal code|police raid|busted|dismantle|summonses|road operation|mat rempit|drunk driving|hit-and-run|illegal immigrants|illegals|pati\b|repatriated|immigration raid|"
    # Bahasa Melayu
    r"jenayah|bunuh|dibunuh|pembunuhan|tikam|ditikam|tembak|ditembak|tetak|ditetak|"
    r"rompak|rompakan|samun|disamun|curi|kecurian|ragut|pecah rumah|peras ugut|pemalsuan|"
    r"polis|ditahan|tangkap|tangkapan|dicekup|diberkas|reman|direman|suspek|siasat|siasatan|rusuhan|"
    r"tipu|penipuan|scam|pecah amanah|pengubahan wang haram|judi|judi dalam talian|buli siber|"
    r"seludup|penyeludupan|dadah|syabu|ganja|ketum|sindiket|pemerdagangan|rampas|dirampas|rampasan|"
    r"rasuah|rogol|dirogol|cabul|dicabul|culik|diculik|pukul|dipukul|dera|didera|keganasan rumah tangga|"
    r"didakwa|dakwaan|dibebaskan|mengaku bersalah|mengaku tidak bersalah|penjara|dipenjara|sebatan|hukuman|denda|didenda|saman|"
    r"mahkamah majistret|mahkamah sesyen|mahkamah tinggi|mahkamah rayuan|mahkamah persekutuan|serbuan polis|pdrm\b|langgar lari"
    r")\b",
    re.I,
)

_CRIME_BODY_WEIGHTS: List[Tuple[str, float]] = [
    ("murder", 2.8), ("murdered", 2.8), ("killing", 2.4), ("bunuh", 2.8), ("dibunuh", 2.8),
    ("robbery", 2.6), ("rompak", 2.6), ("samun", 2.6), ("forgery", 2.8), ("domestic violence", 3.0),
    ("drug", 2.2), ("dadah", 2.6), ("narcotics", 2.6), ("syabu", 2.8), ("syndicate", 2.4), ("sindiket", 2.4),
    ("scam", 2.4), ("scams", 2.4), ("fraud", 2.2), ("penipuan", 2.4), ("online gambling", 2.8), ("child sexual abuse", 3.5),
    ("smuggling", 2.4), ("seludup", 2.4), ("seized", 2.0), ("seizure", 2.0), ("dirampas", 2.2),
    ("bribery", 2.6), ("corruption", 2.4), ("rasuah", 2.6), ("macc", 2.4), ("sprm", 2.4),
    ("arrested", 2.2), ("arrests", 2.2), ("ditahan", 2.2), ("remanded", 2.4), ("reman", 2.4), ("suspect", 2.0), ("suspek", 2.0),
    ("charged", 2.2), ("acquitted", 2.4), ("didakwa", 2.2), ("jailed", 2.4), ("jail", 2.2), ("fined", 2.2), ("penjara", 2.4), ("denda", 2.0), ("penal code", 2.8),
    ("magistrate", 2.4), ("sessions court", 2.4), ("high court", 2.2), ("federal court", 2.2), ("lawsuit", 2.2), ("lawsuits", 2.2),
    ("mahkamah majistret", 2.4), ("mahkamah sesyen", 2.4), ("mahkamah tinggi", 2.2),
    ("theft", 2.2), ("curi", 2.2), ("assault", 2.6), ("rape", 2.8), ("rogol", 2.8), ("cabul", 2.8),
    ("police", 1.6), ("polis", 1.6), ("pdrm", 2.0), ("crime", 2.4), ("jenayah", 2.4), ("summonses", 2.2),
]


def is_crime_news(title: str, summary: str, *, body: str = "") -> Tuple[bool, Optional[str]]:
    """Return (True, reason) if the article is crime/policing/court news (excluded from this map)."""
    title_clean = (title or "").strip()
    m_title = _CRIME_HEADLINE_RE.search(title_clean)
    if m_title:
        return True, f"Crime news excluded ({m_title.group(0)})"

    text_low = f"{summary or ''} {(body or '')[:1000]}".lower()
    score = 0.0
    hits = []
    for kw, w in _CRIME_BODY_WEIGHTS:
        if re.search(rf"\b{re.escape(kw)}\b", text_low):
            score += w
            hits.append(kw)
            if score >= 3.6:
                return True, f"Crime news excluded ({', '.join(hits[:2])})"
    return False, None


def detect_foreign_news(title: str, summary: str) -> Optional[str]:
    """Return rejection reason if article is global/foreign/non-Malaysian; None if Malaysia-relevant."""
    is_my, reason = check_malaysia_relevance(title, summary)
    return None if is_my else (reason or "Non-Malaysian news")


def _infer_state_hint_from_source_or_text(source_name: str, text: str) -> Optional[str]:
    low_src = (source_name or "").lower()
    low_txt = (text or "").lower()
    for state in (
        "Sabah", "Sarawak", "Selangor", "Johor", "Perak", "Kedah", "Kelantan",
        "Terengganu", "Pahang", "Pulau Pinang", "Melaka", "Negeri Sembilan", "Perlis",
    ):
        if state.lower() in low_txt:
            return state
    if "daily express" in low_src:
        return "Sabah"
    if "borneo post" in low_src:
        return "Sarawak"
    return None


def _is_valid_candidate(cand: str) -> bool:
    c = re.sub(r"\s+", " ", cand).strip(" ,.;:()\"'")
    if len(c) < 4 or len(c) > 48:
        return False
    low = c.lower()
    if low in _NON_PLACE_WORDS:
        return False
    words = [w.lower() for w in re.findall(r"[A-Za-z]+", c)]
    if not words or all(w in _NON_PLACE_WORDS for w in words):
        return False
    return True


def extract_candidate_places(title: str, text: str) -> List[str]:
    """Extract ordered Malaysian place candidates directly from what the news says."""
    found: List[str] = []
    seen = set()

    def _add(raw: str):
        c = re.sub(r"\s+", " ", raw).strip(" ,.;:()\"'")
        # Normalize ALL CAPS datelines to Title Case (e.g. "BINGKOR" -> "Bingkor")
        if c.isupper():
            c = c.title()
        # Expand "Kg " -> "Kampung ", "Sg " -> "Sungai " for accurate OSM Nominatim matches
        c = re.sub(r"^Kg\.?\s+", "Kampung ", c, flags=re.I)
        c = re.sub(r"^Sg\.?\s+", "Sungai ", c, flags=re.I)
        c = re.sub(r"^Jln\.?\s+", "Jalan ", c, flags=re.I)
        if _is_valid_candidate(c) and c.lower() not in seen:
            seen.add(c.lower())
            found.append(c)

    # 1. Newspaper dateline at start of summary/article (highest precision: "BINGKOR:", "SOOK:")
    m_dl = _DATELINE_RE.match(text or "")
    if m_dl:
        _add(m_dl.group(1))

    # 2. Specific Malaysian geographic prefixes ("Kampung Merampong", "Sungai Pagalan", "Kg Kahaba")
    for m in _MY_PREFIX_RE.finditer(f"{title}. {text}"):
        _add(m.group(1))

    # 3. Village / Sub-district / Town suffixes ("Sook village", "Dalit Sub-district")
    for m in _MY_SUFFIX_RE.finditer(f"{title}. {text}"):
        _add(m.group(1))

    # 4. Prepositional phrases in headline first, then body ("in Bingkor", "in Sook")
    for m in _PREP_PLACE_RE.finditer(title or ""):
        _add(m.group(1))
    for m in _PREP_PLACE_RE.finditer(text or ""):
        _add(m.group(1))

    return found
