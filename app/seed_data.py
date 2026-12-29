"""Fixed content for the seed: destinations, and the packages shown on the screens."""

CATEGORIES = ["Relaxation", "Adventure", "Romantic", "Luxury", "Cultural", "Family"]

# (name, rating). The first two appear on the screens.
PROVIDERS = [
    ("May Green", 4.9),
    ("Travel Online Agency", 5.0),
    ("Desert Rose Travel", 4.7),
    ("Blue Horizon Tours", 4.6),
    ("Silk Road Journeys", 4.8),
    ("Compass Holidays", 4.4),
    ("Golden Palm Trips", 4.5),
    ("Northern Lights Travel", 4.3),
]

# (city, country, country code, number of generated packages).
# The Home screen shows these three with these package counts.
GETAWAYS = [
    ("Athens", "Greece", "GR", 13),
    ("Phuket", "Thailand", "TH", 10),
    ("Paris", "France", "FR", 8),
]

# Country code, country, cities. Generated packages are spread evenly over these.
OTHER_DESTINATIONS = [
    ("KR", "Korea", ["Seoul", "Busan", "Jeju"]),
    ("GB", "United Kingdom", ["London", "Edinburgh", "Manchester", "Bath"]),
    ("DE", "Germany", ["Munich", "Berlin", "Hamburg", "Cologne"]),
    ("AE", "United Arab Emirates", ["Dubai", "Abu Dhabi", "Ras Al Khaimah"]),
    ("SA", "Saudi Arabia", ["Riyadh", "Jeddah", "AlUla"]),
    ("OM", "Oman", ["Muscat", "Salalah"]),
    ("QA", "Qatar", ["Doha"]),
    ("JO", "Jordan", ["Amman", "Petra", "Aqaba"]),
    ("EG", "Egypt", ["Cairo", "Luxor", "Sharm El Sheikh"]),
    ("MA", "Morocco", ["Marrakesh", "Casablanca", "Fez"]),
    ("TR", "Turkey", ["Istanbul", "Antalya", "Cappadocia"]),
    ("IT", "Italy", ["Rome", "Venice", "Florence", "Milan", "Naples"]),
    ("ES", "Spain", ["Barcelona", "Madrid", "Seville", "Granada"]),
    ("PT", "Portugal", ["Lisbon", "Porto", "Funchal"]),
    ("CH", "Switzerland", ["Zurich", "Geneva", "Interlaken"]),
    ("AT", "Austria", ["Vienna", "Salzburg", "Innsbruck"]),
    ("NL", "Netherlands", ["Amsterdam", "Rotterdam"]),
    ("BE", "Belgium", ["Brussels", "Bruges"]),
    ("CZ", "Czech Republic", ["Prague"]),
    ("HU", "Hungary", ["Budapest"]),
    ("PL", "Poland", ["Krakow", "Warsaw"]),
    ("HR", "Croatia", ["Dubrovnik", "Split"]),
    ("IE", "Ireland", ["Dublin", "Galway"]),
    ("IS", "Iceland", ["Reykjavik"]),
    ("NO", "Norway", ["Oslo", "Bergen", "Tromso"]),
    ("SE", "Sweden", ["Stockholm", "Gothenburg"]),
    ("DK", "Denmark", ["Copenhagen"]),
    ("FI", "Finland", ["Helsinki", "Rovaniemi"]),
    ("GE", "Georgia", ["Tbilisi", "Batumi"]),
    ("AM", "Armenia", ["Yerevan"]),
    ("AZ", "Azerbaijan", ["Baku"]),
    ("UZ", "Uzbekistan", ["Samarkand", "Tashkent"]),
    ("IN", "India", ["Delhi", "Jaipur", "Mumbai", "Kochi"]),
    ("LK", "Sri Lanka", ["Colombo", "Kandy"]),
    ("MV", "Maldives", ["Male"]),
    ("NP", "Nepal", ["Kathmandu", "Pokhara"]),
    ("JP", "Japan", ["Tokyo", "Kyoto", "Osaka", "Sapporo"]),
    ("CN", "China", ["Beijing", "Shanghai"]),
    ("SG", "Singapore", ["Singapore"]),
    ("MY", "Malaysia", ["Kuala Lumpur", "Langkawi", "Penang"]),
    ("ID", "Indonesia", ["Bali", "Jakarta", "Lombok"]),
    ("VN", "Vietnam", ["Hanoi", "Da Nang", "Ho Chi Minh City"]),
    ("PH", "Philippines", ["Manila", "Cebu"]),
    ("AU", "Australia", ["Sydney", "Melbourne", "Cairns"]),
    ("NZ", "New Zealand", ["Auckland", "Queenstown"]),
    ("ZA", "South Africa", ["Cape Town", "Johannesburg"]),
    ("KE", "Kenya", ["Nairobi", "Mombasa"]),
    ("TZ", "Tanzania", ["Zanzibar", "Arusha"]),
    ("US", "United States", ["New York", "San Francisco", "Miami", "Honolulu"]),
    ("CA", "Canada", ["Toronto", "Vancouver", "Banff"]),
    ("MX", "Mexico", ["Cancun", "Mexico City"]),
    ("BR", "Brazil", ["Rio de Janeiro", "Salvador"]),
    ("AR", "Argentina", ["Buenos Aires", "Ushuaia"]),
    ("PE", "Peru", ["Cusco", "Lima"]),
]

TERMS = (
    "Prices are per person in UAE dirhams. Seats are held only while payment is being "
    "processed. Travellers need a valid passport and any visas required."
)

# The packages shown on the screens. Where the screens disagree with themselves
# (London: 5 days and 8 nights; Korea: 4 nights but 10 hotel nights), we keep
# what is shown and record the question in docs/design.md.
SCREEN_PACKAGES = [
    {
        "title": "Historical Korea",
        "city": "Seoul",
        "provider": "May Green",
        "categories": ["Cultural"],
        "days": 5,
        "nights": 4,
        "overview": (
            "This trip offers a deep dive into Korean culture, combining traditional "
            "experiences with modern comforts, all set against the vibrant backdrop of Seoul."
        ),
        "featured_rank": 1,
        "top_rank": 1,
        "trending_rank": 2,
        "details": {
            "flights": [
                "Round-trip from LAX to Seoul Incheon International Airport",
                "Round-trip from LAX to Seoul Incheon International Airport",
            ],
            "transportation": "During the program landmarks",
            "accommodation": [
                {"nights": 5, "hotel": "Lotte Hotel Seoul", "room": "Deluxe Room"},
                {"nights": 2, "hotel": "Lotte Hotel Seoul", "room": "Deluxe Room"},
                {"nights": 3, "hotel": "Lotte Hotel Seoul", "room": "Deluxe Room"},
            ],
            "meals": "Daily breakfast, 2 traditional Korean dinners, and 1 cultural cooking class",
            "program": [
                {
                    "day": 1,
                    "title": "Arrival in Seoul",
                    "activities": ["Airport transfer to hotel", "Evening at leisure"],
                },
                {
                    "day": 2,
                    "title": "Seoul City Tour",
                    "activities": [
                        "Visit Gyeongbokgung Palace, Insadong",
                        "Lunch at a traditional Korean restaurant",
                        "Evening: N Seoul Tower visit",
                    ],
                },
                {
                    "day": 3,
                    "title": "Cultural Experience",
                    "activities": [
                        "Hanbok wearing experience at Bukchon Hanok",
                        "Traditional tea ceremony",
                    ],
                },
                {
                    "day": 4,
                    "title": "Free Day",
                    "activities": [
                        "Explore Seoul at your own pace",
                        "Optional: Korean cooking class",
                    ],
                },
                {
                    "day": 5,
                    "title": "Departure",
                    "activities": [
                        "Transfer to Seoul Incheon Airport",
                        "Departure from Seoul",
                    ],
                },
            ],
        },
    },
    {
        "title": "Summer in London",
        "city": "London",
        "provider": "Travel Online Agency",
        "categories": ["Cultural", "Family"],
        "days": 5,
        "nights": 8,
        "overview": "Summer in the British capital, from Tower Bridge to the royal parks.",
        "featured_rank": 2,
        "top_rank": 3,
        "trending_rank": 1,
    },
    {
        "title": "Coldplay Concert",
        "city": "Munich",
        "provider": "Travel Online Agency",
        "categories": ["Adventure"],
        "days": 1,
        "nights": 0,
        "event_month_day": (6, 25),
        "overview": "See Coldplay live in Munich.",
        "featured_rank": 3,
        "top_rank": 2,
        "trending_rank": 3,
    },
]
