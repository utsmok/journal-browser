import { getRequestConfig } from "next-intl/server";

import about from "../messages/en/about.json";
import admin from "../messages/en/admin.json";
import authors from "../messages/en/authors.json";
import charts from "../messages/en/charts.json";
import cited from "../messages/en/cited.json";
import citedUnits from "../messages/en/citedUnits.json";
import collaborations from "../messages/en/collaborations.json";
import common from "../messages/en/common.json";
import dataPipeline from "../messages/en/dataPipeline.json";
import deals from "../messages/en/deals.json";
import discrepancies from "../messages/en/discrepancies.json";
import docs from "../messages/en/docs.json";
import funders from "../messages/en/funders.json";
import guide from "../messages/en/guide.json";
import home from "../messages/en/home.json";
import mapper from "../messages/en/mapper.json";
import mapperResults from "../messages/en/mapperResults.json";
import mapperViews from "../messages/en/mapperViews.json";
import mapperWorkspace from "../messages/en/mapperWorkspace.json";
import journals from "../messages/en/journals.json";
import orgunits from "../messages/en/orgunits.json";
import publishers from "../messages/en/publishers.json";
import search from "../messages/en/search.json";
import shortlist from "../messages/en/shortlist.json";
import workSignals from "../messages/en/workSignals.json";

// Single locale for now; translations plug in by adding messages/<locale>/
// files and reading the locale from the route here.
const LOCALE = "en";

export default getRequestConfig(async () => ({
  locale: LOCALE,
  // One top-level namespace per file; a page reads its slice with
  // getTranslations("journals") etc.
  messages: {
    common,
    charts,
    cited,
    citedUnits,
    home,
    journals,
    authors,
    orgunits,
    publishers,
    collaborations,
    funders,
    guide,
    deals,
    discrepancies,
    docs,
    about,
    dataPipeline,
    admin,
    search,
    shortlist,
    workSignals,
    mapper,
    mapperWorkspace,
    mapperResults,
    mapperViews,
  },
}));
