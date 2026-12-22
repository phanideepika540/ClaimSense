"""Author the synthetic document bodies for the 64 OCR-Completed fixture documents.

The fixture has metadata only (claimsense_documents.csv). Bodies are written from each claim's own
fields, with the PLANTED FACTS the eval labels depend on (data-shapes.md):
  * 1873  ED report at 03:40 contradicts "no injuries"; FNOL time 02:14, police not called
  * 2092  ED report (whiplash) contradicts "no injuries"   (+ same-Tesla loss 28 days earlier: code)
  * 2238 / 2311  medical report vs "no injuries"
  * 2603  theft, police not contacted; photos: ignition bypassed with no forced entry
  * 2968  carjacking; factory GPS tracker removed before recovery (+ same BMW: code)
  * 2311  estimate excludes electrical and engine teardown: likely understated (hidden damage)
  * 2165  overnight hit and run, no police, but a neighbour witnessed it
Pending-OCR documents get no body. Clean files must not contain fraud cues by accident.

All synthetic. Names are fictional. Usage:  python data/author_documents.py
Output: data/documents/DOC-*.json, each validated through the DocumentContent contract.

Where this comes from (traceability):
  - data-findings.md F8: "Document store holds metadata only ... synthetic document bodies must be
    authored (M2 data shapes)". This script is that authoring step.
  - data-findings.md F4-F7: the planted facts listed above (score-threshold miss, linked VINs,
    medical report vs "no injuries", evidence gaps) so the four agents have something real to read.
  - eval-cases.md: each claim's label (the comment above each block) must stay supportable by its text.
  - problem-statement.md "The constraint": only synthetic data is allowed.
  - risk-register.md #4 (synthetic data may not represent real files): bodies follow each claim's
    own CSV fields and are validated through the same contract the documents API serves.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
from claimsense.contracts import DocumentContent  # noqa: E402

# document_id -> list of page texts. Only OCR-Completed documents get a body (success-criteria.md
# guardrail 4: Pending documents are never readable, so never citable).
B: dict[str, list[str]] = {
    # ---------------------------------------------------------------- CLM-2024-1800  APPROVE
    "DOC-00001": ["FIRST NOTICE OF LOSS. Claim CLM-2024-1800. Policy POL-TXA-88000. Vehicle: 2021 Toyota Camry. "
                  "Date of loss: 14 Feb 2024, approx. 12:20. Location: grocery store parking lot. Claimant statement: "
                  "'I was reversing out of my space when another car backing out of the opposite row hit my rear bumper. "
                  "The other driver apologised and admitted it was their fault.' Injuries: none reported. Police: called to the lot.",
                  "Damage described: rear bumper assembly, trunk lid, rear parking sensors. Vehicle drivable. Claimant signature on file."],
    "DOC-00002": ["WITNESS STATEMENT. I was loading my car two spaces away at about 12:20 on 14 Feb 2024. A grey sedan backing "
                  "out quickly struck the rear of the Toyota Camry, which was moving slowly. The grey sedan's driver got out and "
                  "said it was their fault. Both drivers exchanged details.",
                  "I am not related to either driver. Statement signed and dated 14 Feb 2024."],
    "DOC-00072": ["MUNICIPAL POLICE REPORT. Incident: property-damage collision, private parking lot. Date 14 Feb 2024, 12:41. "
                  "Unit 2 (grey sedan) reversed into Unit 1 (2021 Toyota Camry). Driver of Unit 2 stated they did not check "
                  "behind before reversing. Unit 2 driver at fault. No injuries.",
                  "Officer narrative consistent with both drivers and one independent witness.",
                  "Report number MPD-24-021455. Copies issued to both parties."],
    "DOC-00073": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2021 Toyota Camry. Estimate dated 16 Feb 2024.",
                  "Rear bumper cover replace, energy absorber replace, trunk lid repair and refinish, two rear parking sensors replace.",
                  "Parts $1,640. Labour and paint $1,560.",
                  "Parts and labour total: $3,200. Damage pattern consistent with a low-speed rear impact."],
    "DOC-00074": ["PHOTO LOG: 8 photographs taken by the claimant at the scene on 14 Feb 2024. Rear bumper pushed in at centre, "
                  "trunk lid creased at the lower edge, sensor housings cracked. Second vehicle visible in two photographs with "
                  "matching rear damage. Damage consistent with the reported parking-lot collision."],

    # ---------------------------------------------------------------- CLM-2024-1873  FLAG
    "DOC-00003": ["FIRST NOTICE OF LOSS. Claim CLM-2024-1873. Policy POL-TXA-88113. Vehicle: 2023 BMW 540i xDrive, VIN "
                  "WBA7J2C09PCK55832. Date of loss: 22 Jan 2024, approx. 02:14. Location: median barrier, eastbound frontage "
                  "road. Claimant statement: 'The car drifted left and hit the barrier. Nobody else was around. Road was clear "
                  "and dry.' Injuries: none reported by claimant. Police: not called.",
                  "Damage described: both driver-side doors, front quarter panel, airbags deployed. Vehicle towed to storage. "
                  "Claimant signature on file."],
    "DOC-00004": ["RENTAL RECEIPT. Rental agreement opened 23 Jan 2024 for a full-size sedan. Daily rate $68. "
                  "Agreement open at time of upload; 3 days billed to date, $204."],
    "DOC-00005": ["PHOTO LOG: 1 sheet, 6 photographs taken at the storage yard on 22 Jan 2024. Driver-side doors pushed in, "
                  "front quarter panel torn, both front airbags and the driver curtain airbag deployed. Barrier paint transfer "
                  "on the front left corner."],
    "DOC-00006": ["EMERGENCY DEPARTMENT DISCHARGE SUMMARY. Patient presented 22 Jan 2024 at 03:40 after a single-vehicle "
                  "collision. Complaints: left shoulder pain, seatbelt abrasion. Imaging: no fracture. Discharged same day."],

    # ---------------------------------------------------------------- CLM-2024-1946  ROUTE (total loss + injury)
    "DOC-00008": ["FIRST NOTICE OF LOSS. Claim CLM-2024-1946. Policy POL-TXA-88226. Vehicle: 2019 Honda Civic LX. "
                  "Date of loss: 20 Feb 2024, approx. 17:35. Claimant statement: 'I was going through the intersection on a "
                  "green light when a car ran the red light and hit my door at speed.' Injuries: yes, driver taken to hospital. "
                  "Police: HPD attended.",
                  "Damage described: full driver-side structural damage, all airbags deployed, frame bent. Vehicle towed."],
    "DOC-00009": ["EMERGENCY DEPARTMENT REPORT. Patient admitted 20 Feb 2024 after a side-impact collision. Fractured left "
                  "clavicle, two cracked ribs, concussion. Admitted overnight for observation.",
                  "Discharged 21 Feb 2024 with sling and follow-up in orthopaedics in 2 weeks. Off work 6 weeks."],
    "DOC-00010": ["WITNESS STATEMENT. I was waiting to cross at the corner on 20 Feb 2024 around 17:35. The light was red for "
                  "the white SUV, which did not slow down and struck the Honda Civic in the driver door. The Civic had a green light."],
    "DOC-00011": ["POLICE INCIDENT REPORT (HPD). Date 20 Feb 2024, 17:36. Two-vehicle collision at a signalled intersection.",
                  "Vehicle 2 (white SUV) entered on red and struck Vehicle 1 (2019 Honda Civic LX) on the driver side at an "
                  "estimated 45 mph. Driver of Vehicle 2 cited for running a red light. Third party at fault.",
                  "Vehicle 1 driver transported by EMS. Report number HPD-24-0220-117."],

    # ---------------------------------------------------------------- CLM-2024-2019  DENY (hail on Liability Only)
    "DOC-00012": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2019. Policy POL-TXA-88339. Vehicle: 2020 Ford F-150 XLT. "
                  "Date of loss: 23 Feb 2024, approx. 15:10. Claimant statement: 'Severe thunderstorm with hail about two "
                  "inches across. The truck was parked in my driveway.' Injuries: none. Police: storm report filed with the city.",
                  "Damage described: hood with more than 90 dents, roof panel, cracked windshield, both mirrors."],
    "DOC-00013": ["POLICE INCIDENT REPORT. Weather event log, 23 Feb 2024. Hailstorm confirmed by the NOAA station at 15:05.",
                  "Multiple vehicles damaged on the claimant's street. Damage to the insured truck recorded by the officer.",
                  "No criminal element. Report reference WX-24-0223-09."],
    "DOC-00014": ["RENTAL RECEIPT. Pickup rental from 25 Feb 2024, 4 days, total $312."],
    "DOC-00015": ["WITNESS STATEMENT. I live next door. Hail started around 15:00 on 23 Feb 2024 and lasted about ten minutes. "
                  "Stones were the size of golf balls. My car was damaged the same way as my neighbour's truck."],

    # ---------------------------------------------------------------- CLM-2024-2092  FLAG (linked + medical)
    "DOC-00017": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2092. Policy POL-TXA-88452. Vehicle: 2022 Tesla Model 3, VIN "
                  "5YJ3E1EA0NF123456. Date of loss: 13 Feb 2024, approx. 16:50. Claimant statement: 'I was struck from behind "
                  "on the highway and pulled over safely.' Injuries: none. Police: report made.",
                  "Damage described: trunk lid, rear bumper, exhaust, tow hitch. Repair amount stated by claimant: $6,400. "
                  "No repair estimate attached."],
    "DOC-00019": ["EMERGENCY DEPARTMENT DISCHARGE SUMMARY. Patient seen 14 Feb 2024 reporting neck pain since a rear-end "
                  "collision the previous afternoon. Diagnosis: cervical strain (whiplash). Prescribed anti-inflammatories and "
                  "a soft collar.",
                  "Follow-up physiotherapy referral, 6 sessions. Off work 1 week."],
    "DOC-00020": ["POLICE INCIDENT REPORT. Date 13 Feb 2024, 17:05. Rear-end collision on the highway shoulder.",
                  "Following vehicle left the scene before the officer arrived; partial plate recorded by the claimant.",
                  "Damage to the insured vehicle noted at the rear. No injury reported to the officer at the scene.",
                  "Report number HPD-24-0213-208.", "Copy issued to the claimant."],
    "DOC-00021": ["RENTAL RECEIPT. Rental opened 13 Feb 2024, compact car, 6 days, total $294."],

    # ---------------------------------------------------------------- CLM-2024-2165  ROUTE (held out)
    "DOC-00022": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2165. Policy POL-TXA-88565. Vehicle: 2018 Chevrolet Silverado. "
                  "Date of loss: 5 Feb 2024. Claimant statement: 'My truck was parked overnight in the apartment complex lot. "
                  "In the morning the driver door and rear quarter panel were smashed. Nobody left a note.' Injuries: none. "
                  "Police: not contacted.",
                  "Damage described: driver door, rear quarter panel, mirror."],
    "DOC-00023": ["WITNESS STATEMENT. I am a neighbour in the same complex. Around 01:30 on 5 Feb 2024 I heard a loud bang and "
                  "saw a dark pickup reversing away from the silver Silverado and leaving the lot. I did not get the plate.",
                  "I told the owner the next morning. Statement signed 9 Feb 2024."],
    "DOC-00024": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2018 Chevrolet Silverado. Driver door replace, rear quarter "
                  "panel repair, mirror replace, refinish. Parts and labour total: $4,200. Estimate dated 9 Feb 2024."],

    # ---------------------------------------------------------------- CLM-2024-2238  DENY (animal on Liability Only)
    "DOC-00025": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2238. Policy POL-TXA-88678. Vehicle: 2020 Subaru Outback. "
                  "Date of loss: 24 Jan 2024, approx. 17:40 (dusk). Claimant statement: 'A deer ran out on the rural highway and "
                  "I hit it.' Injuries: none. Police: deputy attended.",
                  "Damage described: hood, grille, radiator, left headlight assembly."],
    "DOC-00026": ["EMERGENCY DEPARTMENT DISCHARGE SUMMARY. Patient seen 24 Jan 2024 at 19:05 after striking a deer while driving. "
                  "Laceration to the forehead from the deployed airbag, closed with 4 sutures. Mild headache.",
                  "Concussion screen negative. Discharged home.", "Suture removal in 7 days.",
                  "Advised to return if symptoms worsen.", "Signed: attending physician.", "Page 6: billing summary."],
    "DOC-00027": ["WITNESS STATEMENT. I was driving behind the Subaru on 24 Jan 2024 around 17:40. A deer crossed from the "
                  "tree line and the Subaru hit it. The driver stopped and called for help."],
    "DOC-00028": ["PHOTO LOG: 6 photographs. Hood buckled, grille broken, radiator pushed back, left headlight shattered. "
                  "Animal hair in the grille. Damage consistent with an animal strike."],

    # ---------------------------------------------------------------- CLM-2024-2311  ROUTE (hidden damage + medical)
    "DOC-00029": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2311. Policy POL-TXA-88791. Vehicle: 2021 Hyundai Tucson. "
                  "Date of loss: 7 Feb 2024, approx. 16:00. Claimant statement: 'Flash flood on my street. Water came up over "
                  "the bonnet before I could get out. The engine stopped.' Injuries: none. Police: not called; area declared "
                  "a flood zone event.",
                  "Damage described: engine hydrolocked, full interior, electrical systems."],
    "DOC-00030": ["URGENT CARE REPORT. Patient seen 10 Feb 2024. Wading through flood water on 7 Feb 2024 to leave the vehicle; "
                  "cut to the right shin, now infected. Cleaned, dressed, antibiotics prescribed.",
                  "Tetanus booster given.", "Review in 5 days."],
    "DOC-00031": ["RENTAL RECEIPT. Rental from 9 Feb 2024, compact SUV, 7 days, total $385."],
    "DOC-00032": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2021 Hyundai Tucson. Estimate dated 7 Feb 2024. Interior "
                  "strip-out, carpets and seats replace, engine replace (hydrolocked). Parts and labour total: $18,500. "
                  "NOTE: this estimate excludes the electrical harness, control modules and transmission, which cannot be "
                  "assessed until teardown. Final cost is likely to be higher."],

    # ---------------------------------------------------------------- CLM-2024-2384  APPROVE (held out)
    "DOC-00033": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2384. Policy POL-TXA-88904. Vehicle: 2019 Jeep Grand Cherokee. "
                  "Date of loss: 16 Feb 2024, approx. 13:00 to 17:30 while parked at work. Claimant statement: 'When I came back "
                  "to the parking garage the paint was keyed and both mirrors were smashed.' Injuries: none. Police: report made "
                  "by phone; the garage operator has requested the surveillance footage.",
                  "Damage described: hood, roof, both doors deep scratches; both mirrors broken. Amount stated: $3,600."],
    "DOC-00034": ["PHOTO LOG: 1 sheet, 9 photographs taken in the parking garage on 16 Feb 2024. Long key scratches across the "
                  "hood, roof and both front doors; both mirror housings broken. Damage consistent with vandalism."],

    # ---------------------------------------------------------------- CLM-2024-2457  ROUTE (total loss + injury)
    "DOC-00035": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2457. Policy POL-TXA-89017. Vehicle: 2022 Mazda CX-5. "
                  "Date of loss: 27 Jan 2024, approx. 07:50. Claimant statement: 'Black ice on the overpass. I lost control and "
                  "the car rolled over one and a half times.' Injuries: yes. Police: state patrol attended.",
                  "Damage described: roof crush, all airbags deployed, structural damage."],
    "DOC-00036": ["EMERGENCY DEPARTMENT REPORT. Patient brought in by EMS on 27 Jan 2024 after a rollover. Fractured right wrist, "
                  "chest wall contusion, cervical strain.",
                  "Wrist set in a cast.", "Observation 6 hours, discharged.", "Orthopaedic follow-up in 10 days.",
                  "Off work 4 weeks."],
    "DOC-00037": ["PHOTO LOG: 1 sheet, 12 photographs at the tow yard on 29 Jan 2024. Roof crushed above the driver seat, A and B "
                  "pillars deformed, all airbags deployed, glass broken throughout."],

    # ---------------------------------------------------------------- CLM-2024-2530  DENY (expired 2023)
    "DOC-00039": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2530. Policy POL-TXA-89130. Vehicle: 2023 Honda CR-V. "
                  "Date of loss: 1 Mar 2024, approx. 18:15. Claimant statement: 'Backing out of my employer's parking garage I hit "
                  "a concrete pillar.' Injuries: none. Police: not needed, private property.",
                  "Damage described: rear bumper, tailgate, tow hitch receiver."],
    "DOC-00040": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2023 Honda CR-V. Estimate dated 5 Mar 2024.",
                  "Rear bumper cover replace, tailgate repair and refinish, hitch receiver replace.",
                  "Parts and labour total: $2,800."],

    # ---------------------------------------------------------------- CLM-2024-2603  FLAG (theft, no police, bypass)
    "DOC-00041": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2603. Policy POL-TXA-89243. Vehicle: 2020 Volkswagen Tiguan. "
                  "Date of loss: 10 Jan 2024. Claimant statement: 'My car was stolen from outside my house. A friend found it "
                  "72 hours later in an industrial estate with the inside wrecked.' Injuries: none. Police: not contacted; "
                  "claimant says they did not think it was worth reporting.",
                  "Damage described: ignition damage, steering column, interior stripped."],
    "DOC-00042": ["PHOTO LOG: 7 photographs at the recovery location. Ignition cylinder bypassed and steering column cover "
                  "removed; no forced entry on any door, window or lock. Seats, head unit and trim panels removed. "
                  "Exterior undamaged."],
    "DOC-00043": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2020 Volkswagen Tiguan. Ignition and steering column replace, "
                  "full interior refit, head unit replace. Parts and labour total: $12,400. Estimate dated 14 Jan 2024."],

    # ---------------------------------------------------------------- CLM-2024-2676  DENY (pileup on Liability Only)
    "DOC-00044": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2676. Policy POL-TXA-89356. Vehicle: 2021 Nissan Rogue. "
                  "Date of loss: 23 Feb 2024, approx. 08:20. Claimant statement: 'Three-car chain collision on I-10. I was the "
                  "second car; I was pushed into the car in front.' Injuries: yes. Police: state patrol attended.",
                  "Damage described: front end, airbags, radiator, transmission damage."],
    "DOC-00045": ["EMERGENCY DEPARTMENT REPORT. Two patients from the insured vehicle seen 23 Feb 2024 after a multi-vehicle "
                  "collision. Driver: sternal bruising from the seatbelt. Passenger: whiplash.",
                  "Both discharged same day.", "Passenger referred to physiotherapy.", "Follow-up with primary care.",
                  "Billing summary attached."],
    "DOC-00047": ["WITNESS STATEMENT. I was the third car in the chain on I-10 on 23 Feb 2024. Traffic stopped suddenly; the "
                  "first car braked, the Nissan Rogue braked, and the car behind me pushed me into the Rogue."],

    # ---------------------------------------------------------------- CLM-2024-2749  APPROVE
    "DOC-00049": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2749. Policy POL-TXA-89469. Vehicle: 2018 Ram 1500. "
                  "Date of loss: 6 Feb 2024, approx. 11:30. Claimant statement: 'A car in the next lane merged into me without "
                  "signalling at about 45 mph and scraped down my driver side.' Injuries: none. Police: report made.",
                  "Damage described: driver door, mirror, rear quarter panel."],
    "DOC-00050": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2018 Ram 1500. Driver door repair and refinish, mirror replace, "
                  "rear quarter panel repair. Parts and labour total: $5,200. Estimate dated 8 Feb 2024."],
    "DOC-00052": ["RENTAL RECEIPT. Pickup rental from 7 Feb 2024, 3 days, total $219."],
    "DOC-00053": ["WITNESS STATEMENT. I was driving behind both vehicles on 6 Feb 2024 around 11:30. The blue sedan moved into "
                  "the Ram's lane without signalling and scraped along its driver side.",
                  "Both vehicles pulled over. I gave my number to the Ram driver."],

    # ---------------------------------------------------------------- CLM-2024-2822  DENY (3 days after term end)
    "DOC-00054": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2822. Policy POL-TXA-89582. Vehicle: 2022 Kia Sorento. "
                  "Date of loss: 31 Jan 2024, approx. 08:05. Claimant statement: 'I hit a large pothole on the way to work. The "
                  "front tyre blew out and the car pulled hard to the right.' Injuries: none. Police: city pothole report filed.",
                  "Damage described: two tyres, rim, lower control arm, alignment."],
    "DOC-00055": ["PHOTO LOG: 5 photographs. Front right tyre sidewall split, rear right tyre bulged, front right rim bent, "
                  "control arm visibly deformed. Damage consistent with a pothole impact."],

    # ---------------------------------------------------------------- CLM-2024-2895  APPROVE (storm)
    "DOC-00056": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2895. Policy POL-TXA-88000. Vehicle: 2021 Toyota Camry. "
                  "Date of loss: 27 Jan 2024, approx. 15:30. Claimant statement: 'During the named storm a large oak branch fell "
                  "on my car parked on the street.' Injuries: none. Police: storm damage reported.",
                  "Damage described: roof dents, windshield shattered, hood."],
    "DOC-00057": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2021 Toyota Camry. Estimate dated 28 Jan 2024.",
                  "Roof skin repair, windshield replace, hood replace and refinish. Parts and labour total: $9,200. "
                  "Damage consistent with a falling branch."],
    "DOC-00060": ["PHOTO LOG: 1 sheet, 6 photographs on the street on 28 Jan 2024. Oak branch resting across the roof and "
                  "hood, windshield shattered, roof dented. Storm debris visible along the street."],

    # ---------------------------------------------------------------- CLM-2024-2968  FLAG (linked + GPS tracker)
    "DOC-00061": ["FIRST NOTICE OF LOSS. Claim CLM-2024-2968. Policy POL-TXA-88113. Vehicle: 2023 BMW 540i xDrive, VIN "
                  "WBA7J2C09PCK55832. Date of loss: 19 Jan 2024, approx. 20:45. Claimant statement: 'A man with a gun took my "
                  "car outside a convenience store. The police found it three days later.' Injuries: yes, bruised wrist. "
                  "Police: reported the same evening.",
                  "Recovery note: vehicle recovered 22 Jan 2024. The factory GPS tracker unit had been removed before the "
                  "theft was reported, so the vehicle could not be located. Damage described: ignition, door locks, interior "
                  "damage."],
    "DOC-00062": ["URGENT CARE REPORT. Patient seen 20 Jan 2024. Bruising to the left wrist after being pushed during a "
                  "carjacking the previous evening.",
                  "X-ray: no fracture.", "Compression bandage.", "No follow-up required.", "Signed."],

    # ---------------------------------------------------------------- CLM-2024-3041  APPROVE
    "DOC-00064": ["FIRST NOTICE OF LOSS. Claim CLM-2024-3041. Policy POL-TXA-88226. Vehicle: 2019 Honda Civic LX. "
                  "Date of loss: 27 Feb 2024, approx. 10:10. Claimant statement: 'Fender-bender at a red light. I rolled into the "
                  "car in front at low speed. We both stayed and swapped details.' Injuries: none. Police: report made.",
                  "Damage described: front bumper cover, hood latch, driver headlight."],
    "DOC-00065": ["PHOTO LOG: 5 photographs taken 2 Mar 2024. Front bumper cover cracked, hood misaligned at the latch, driver "
                  "headlight lens broken. Damage consistent with a low-speed frontal impact."],
    "DOC-00066": ["REPAIR ESTIMATE, licensed body shop. Vehicle 2019 Honda Civic LX. Front bumper cover replace, hood latch "
                  "replace, driver headlight replace. Parts and labour total: $4,800. Estimate dated 1 Mar 2024."],

    # ---------------------------------------------------------------- CLM-2024-3114  DENY (fire on Liability Only)
    "DOC-00067": ["FIRST NOTICE OF LOSS. Claim CLM-2024-3114. Policy POL-TXA-88339. Vehicle: 2020 Ford F-150 XLT. "
                  "Date of loss: 31 Jan 2024, approx. 19:20. Claimant statement: 'A neighbour's car caught fire in our shared "
                  "garage and the fire spread to my truck.' Injuries: none. Police and fire department attended.",
                  "Damage described: extensive fire and smoke damage to the hood, engine and windshield."],
    "DOC-00068": ["RENTAL RECEIPT. Pickup rental from 2 Feb 2024, 10 days, total $780."],

    # ---------------------------------------------------------------- CLM-2024-3187  ROUTE (total loss + injury)
    "DOC-00069": ["FIRST NOTICE OF LOSS. Claim CLM-2024-3187. Policy POL-TXA-88452. Vehicle: 2022 Tesla Model 3, VIN "
                  "5YJ3E1EA0NF123456. Date of loss: 16 Jan 2024, approx. 18:10. Claimant statement: 'I rear-ended a trailer that "
                  "was stopped in my lane. The car went under the trailer.' Injuries: yes. Police: report made.",
                  "Damage described: hood crushed, engine bay, frame deformation, airbags deployed. Repair amount stated: "
                  "$38,500. No repair estimate attached."],
    "DOC-00070": ["EMERGENCY DEPARTMENT REPORT. Patient seen 16 Jan 2024 after an underride collision. Facial lacerations, "
                  "fractured nose, chest bruising from the airbag.",
                  "Lacerations sutured.", "ENT follow-up for the nasal fracture.", "Discharged same day.", "Off work 2 weeks."],
    "DOC-00071": ["RENTAL RECEIPT. Rental from 19 Jan 2024, mid-size sedan, 14 days, total $826."],
}


def main() -> None:
    """Write one validated DocumentContent JSON per OCR-Completed fixture document.

    What it does: checks that bodies exist for exactly the Completed documents in the metadata CSV
    (none missing, none for Pending), then writes data/documents/DOC-*.json with a sha256 of the text.
    Where stated: data-findings.md F8; contracts.md, documents API (`GET /documents/{document_id}`
    returns DocumentContent only when OCR is Completed; "content_sha256 lets any citation be
    re-verified later").
    """
    out = HERE / "documents"
    out.mkdir(exist_ok=True)
    with open(HERE / "fixtures" / "claimsense_documents.csv", encoding="utf-8-sig", newline="") as f:
        meta = {r["document_id"]: r for r in csv.DictReader(f)}
    completed = {d for d, r in meta.items() if r["ocr_status"] == "Completed"}
    missing, extra = completed - B.keys(), B.keys() - completed
    assert not missing and not extra, f"missing bodies {sorted(missing)}; bodies for non-completed {sorted(extra)}"
    for did in sorted(B):
        r = meta[did]
        pages = [{"page": i, "text": t} for i, t in enumerate(B[did], 1)]
        doc = DocumentContent(document_id=did, claim_id=r["claim_id"], document_type=r["document_type"],
                              ocr_status="Completed", pages=pages,
                              content_sha256=hashlib.sha256("\n".join(p["text"] for p in pages).encode()).hexdigest())
        (out / f"{did}.json").write_text(json.dumps(doc.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")
    print(f"wrote {len(B)} document bodies to {out}")


if __name__ == "__main__":
    main()
